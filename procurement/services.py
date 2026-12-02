import csv
import hashlib
import io
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import PurePosixPath

from django.db import transaction

from .models import AuditEvent, ImportBatch, Tender

MAX_IMPORT_BYTES = 5 * 1024 * 1024
MAX_IMPORT_ROWS = 10_000
CSV_COLUMNS = {
    "reference",
    "entity",
    "county",
    "item",
    "specification",
    "category",
    "supplier",
    "unit",
    "currency",
    "unit_price",
    "quantity",
    "procurement_status",
    "published_on",
    "benchmark_price",
    "benchmark_source",
    "benchmark_observed_on",
    "benchmark_region",
}


class ImportValidationError(ValueError):
    def __init__(self, errors):
        self.errors = errors
        super().__init__("The CSV contains invalid rows.")


def _decimal(value, field, row_number, *, required=True, positive=False, decimal_places=2):
    value = (value or "").strip()
    if not value and not required:
        return None
    try:
        parsed = Decimal(value)
    except (InvalidOperation, ValueError):
        raise ValueError(f"Row {row_number}: {field} must be a valid decimal number.")
    if not parsed.is_finite() or (positive and parsed <= 0) or (not positive and parsed < 0):
        expectation = "greater than zero" if positive else "zero or greater"
        raise ValueError(f"Row {row_number}: {field} must be {expectation}.")
    try:
        normalized = parsed.quantize(Decimal(1).scaleb(-decimal_places))
    except InvalidOperation:
        raise ValueError(f"Row {row_number}: {field} has too many digits.")
    if normalized != parsed or parsed.adjusted() >= 14 - decimal_places:
        raise ValueError(f"Row {row_number}: {field} has too many digits or decimal places.")
    return normalized


def _date(value, field, row_number, *, required=True):
    value = (value or "").strip()
    if not value and not required:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"Row {row_number}: {field} must use YYYY-MM-DD format.")


def parse_tender_csv(content: bytes, existing_references=None):
    if len(content) > MAX_IMPORT_BYTES:
        raise ImportValidationError(["CSV file must be 5 MB or smaller."])
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ImportValidationError(["CSV must be encoded as UTF-8."])

    reader = csv.DictReader(io.StringIO(text, newline=""))
    fieldnames = reader.fieldnames or []
    headers = set(fieldnames)
    if len(fieldnames) != len(headers) or any(not name for name in fieldnames):
        raise ImportValidationError(["CSV headers must be non-empty and unique."])
    if headers != CSV_COLUMNS:
        missing = sorted(CSV_COLUMNS - headers)
        unexpected = sorted(headers - CSV_COLUMNS)
        details = []
        if missing:
            details.append("missing columns: " + ", ".join(missing))
        if unexpected:
            details.append("unexpected columns: " + ", ".join(unexpected))
        raise ImportValidationError(["CSV headers are invalid (" + "; ".join(details) + ")."])

    known_references = set(existing_references or ())
    records = []
    errors = []
    seen = set()
    for row_number, raw in enumerate(reader, start=2):
        if None in raw:
            errors.append(f"Row {row_number}: row has more values than the header.")
            continue
        if not any((value or "").strip() for value in raw.values()):
            continue
        if row_number > MAX_IMPORT_ROWS + 1:
            errors.append(f"CSV has more than {MAX_IMPORT_ROWS} data rows.")
            break
        try:
            reference = (raw["reference"] or "").strip()
            if not reference or len(reference) > 80:
                raise ValueError(f"Row {row_number}: reference is required (max 80 characters).")
            if reference in known_references or reference in seen:
                raise ValueError(f"Row {row_number}: reference {reference!r} is duplicated or already imported.")
            seen.add(reference)

            required_fields = {
                "entity": 180,
                "item": 180,
                "category": 100,
                "unit": 60,
                "procurement_status": 60,
            }
            values = {}
            for field, max_length in required_fields.items():
                value = (raw[field] or "").strip()
                if not value or len(value) > max_length:
                    raise ValueError(
                        f"Row {row_number}: {field} is required (max {max_length} characters)."
                    )
                values[field] = value
            for field, max_length in {
                "county": 80,
                "specification": 500,
                "supplier": 180,
                "benchmark_source": 255,
                "benchmark_region": 80,
            }.items():
                value = (raw[field] or "").strip()
                if len(value) > max_length:
                    raise ValueError(f"Row {row_number}: {field} exceeds {max_length} characters.")
                values[field] = value

            currency = (raw["currency"] or "").strip().upper()
            if currency != "KES":
                raise ValueError(f"Row {row_number}: currency must be KES.")

            benchmark_price = _decimal(
                raw["benchmark_price"], "benchmark_price", row_number,
                required=False, positive=True, decimal_places=2,
            )
            benchmark_source = values["benchmark_source"]
            benchmark_observed_on = _date(
                raw["benchmark_observed_on"], "benchmark_observed_on", row_number,
                required=False,
            )
            if benchmark_price is not None and (not benchmark_source or not benchmark_observed_on):
                raise ValueError(
                    f"Row {row_number}: benchmark price requires its source and observation date."
                )
            if benchmark_price is None and (
                benchmark_source or benchmark_observed_on or values["benchmark_region"]
            ):
                raise ValueError(
                    f"Row {row_number}: benchmark source/date require a benchmark price."
                )

            values.update({
                "reference": reference,
                "currency": currency,
                "unit_price": _decimal(
                    raw["unit_price"], "unit_price", row_number, positive=True,
                    decimal_places=2,
                ),
                "quantity": _decimal(
                    raw["quantity"], "quantity", row_number, positive=True,
                    decimal_places=3,
                ),
                "published_on": _date(raw["published_on"], "published_on", row_number),
                "benchmark_price": benchmark_price,
                "benchmark_observed_on": benchmark_observed_on,
            })
            records.append(values)
        except ValueError as error:
            errors.append(str(error))
        if len(errors) >= 50:
            errors.append("Further row errors omitted.")
            break

    if not records and not errors:
        errors.append("CSV contains no tender rows.")
    if errors:
        raise ImportValidationError(errors)
    return records


@transaction.atomic
def import_tender_csv(*, content, filename, actor):
    checksum = hashlib.sha256(content).hexdigest()
    if ImportBatch.objects.filter(sha256=checksum).exists():
        raise ImportValidationError(["This exact file has already been imported."])
    existing = Tender.objects.values_list("reference", flat=True)
    records = parse_tender_csv(content, existing)
    batch = ImportBatch.objects.create(
        source_name=PurePosixPath(filename.replace("\\", "/")).name[:255],
        sha256=checksum,
        imported_by=actor,
        row_count=len(records),
    )
    Tender.objects.bulk_create(
        [Tender(**record, import_batch=batch) for record in records],
        batch_size=500,
    )
    AuditEvent.objects.create(
        actor=actor,
        action="csv_import",
        object_type="ImportBatch",
        object_id=str(batch.pk),
        metadata={"row_count": len(records), "sha256": checksum},
    )
    return batch
