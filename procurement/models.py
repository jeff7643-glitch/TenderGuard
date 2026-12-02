import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class ImportBatch(models.Model):
    source_name = models.CharField(max_length=255)
    sha256 = models.CharField(max_length=64, unique=True)
    imported_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="tender_imports",
    )
    row_count = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.source_name} ({self.row_count} rows)"


class Tender(models.Model):
    reference = models.CharField(max_length=80, unique=True)
    entity = models.CharField(max_length=180)
    county = models.CharField(max_length=80, blank=True)
    item = models.CharField(max_length=180)
    specification = models.CharField(max_length=500, blank=True)
    category = models.CharField(max_length=100)
    supplier = models.CharField(max_length=180, blank=True)
    unit = models.CharField(max_length=60, default="unit")
    currency = models.CharField(max_length=3, default="KES")
    unit_price = models.DecimalField(max_digits=14, decimal_places=2)
    quantity = models.DecimalField(max_digits=14, decimal_places=3)
    procurement_status = models.CharField(max_length=60)
    published_on = models.DateField()
    benchmark_price = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    benchmark_source = models.CharField(max_length=255, blank=True)
    benchmark_observed_on = models.DateField(null=True, blank=True)
    benchmark_region = models.CharField(max_length=80, blank=True)
    is_published = models.BooleanField(default=False)
    import_batch = models.ForeignKey(
        ImportBatch, on_delete=models.PROTECT, related_name="tenders"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-published_on", "reference"]
        permissions = [
            ("publish_tender", "Can publish tender records to the public site"),
            ("import_tender", "Can import tender CSV files"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(unit_price__gte=0),
                name="tender_unit_price_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(quantity__gte=0),
                name="tender_quantity_nonnegative",
            ),
            models.CheckConstraint(
                condition=models.Q(benchmark_price__isnull=True)
                | models.Q(benchmark_price__gt=0),
                name="tender_benchmark_price_positive",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        benchmark_price__isnull=True,
                        benchmark_source="",
                        benchmark_observed_on__isnull=True,
                        benchmark_region="",
                    )
                    | models.Q(
                        benchmark_price__isnull=False,
                        benchmark_source__gt="",
                        benchmark_observed_on__isnull=False,
                    )
                ),
                name="tender_benchmark_has_provenance",
            ),
            models.CheckConstraint(
                condition=models.Q(currency="KES"),
                name="tender_currency_is_kes",
            ),
        ]
        indexes = [
            models.Index(
                fields=("is_published", "published_on"),
                name="tender_public_date_idx",
            ),
            models.Index(
                fields=("is_published", "item", "unit"),
                name="tender_compare_item_idx",
            ),
        ]

    def __str__(self):
        return f"{self.reference}: {self.item}"

    def clean(self):
        super().clean()
        if self.currency != "KES":
            raise ValidationError({"currency": "Only KES records are supported in this release."})
        if self.benchmark_price is not None:
            if not self.benchmark_source or not self.benchmark_observed_on:
                raise ValidationError({
                    "benchmark_price": "A benchmark needs its source and observation date."
                })
        elif self.benchmark_source or self.benchmark_observed_on or self.benchmark_region:
            raise ValidationError({
                "benchmark_source": "Benchmark source details require a benchmark price."
            })


class CitizenReport(models.Model):
    class Category(models.TextChoices):
        PRICE = "price", "Price concern"
        WORK = "work", "Work not completed"
        QUALITY = "quality", "Quality concern"
        OTHER = "other", "Other"

    class Status(models.TextChoices):
        RECEIVED = "received", "Received"
        REVIEW = "review", "In review"
        REFERRED = "referred", "Referred"
        CLOSED = "closed", "Closed"

    public_reference = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    tender = models.ForeignKey(
        Tender,
        on_delete=models.SET_NULL,
        related_name="citizen_reports",
        null=True,
        blank=True,
    )
    category = models.CharField(max_length=16, choices=Category.choices)
    description = models.TextField(max_length=2000)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.RECEIVED
    )
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-received_at"]
        indexes = [
            models.Index(fields=("status", "received_at"), name="report_status_date_idx"),
        ]

    def __str__(self):
        return f"{self.public_reference} ({self.get_status_display()})"


class AuditEvent(models.Model):
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tenderguard_audit_events",
    )
    action = models.CharField(max_length=80)
    object_type = models.CharField(max_length=80)
    object_id = models.CharField(max_length=80)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.action}: {self.object_type} {self.object_id}"
