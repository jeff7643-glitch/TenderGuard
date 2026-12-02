import csv
import io
import json
from datetime import date

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase

from .models import AuditEvent, CitizenReport, ImportBatch, Tender
from .services import CSV_COLUMNS, ImportValidationError, import_tender_csv, parse_tender_csv

User = get_user_model()


def tender_csv(**overrides):
    row = {
        "reference": "KC-DEMO-001",
        "entity": "Kisii County",
        "county": "Kisii",
        "item": "Laptop computer",
        "specification": "14-inch, 16 GB RAM",
        "category": "Electronics",
        "supplier": "Example Supplier",
        "unit": "each",
        "currency": "KES",
        "unit_price": "72000.00",
        "quantity": "10",
        "procurement_status": "Awarded",
        "published_on": "2026-09-10",
        "benchmark_price": "68000.00",
        "benchmark_source": "Approved quotation register",
        "benchmark_observed_on": "2026-08-20",
        "benchmark_region": "Kisii",
    }
    row.update(overrides)
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=sorted(CSV_COLUMNS))
    writer.writeheader()
    writer.writerow(row)
    return output.getvalue().encode("utf-8")


class ImportServiceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(identifier="importer@example.test", password="secure-test-pass")

    def test_valid_csv_parses_benchmark_provenance(self):
        records = parse_tender_csv(tender_csv())
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["published_on"], date(2026, 9, 10))
        self.assertEqual(records[0]["benchmark_source"], "Approved quotation register")

    def test_price_benchmark_requires_source_and_observation_date(self):
        with self.assertRaises(ImportValidationError):
            parse_tender_csv(tender_csv(benchmark_source="", benchmark_observed_on=""))

    def test_duplicate_reference_rejects_the_entire_file(self):
        data = tender_csv()
        with self.assertRaises(ImportValidationError):
            parse_tender_csv(data, existing_references={"KC-DEMO-001"})
        with self.assertRaises(ImportValidationError):
            parse_tender_csv(tender_csv(unit_price="1.234"))

    def test_tender_model_rejects_benchmark_without_provenance(self):
        record = Tender(
            reference="INVALID-001",
            entity="Test entity",
            item="Test item",
            category="General",
            unit="each",
            currency="KES",
            unit_price="100.00",
            quantity="1",
            procurement_status="Published",
            published_on=date(2026, 9, 1),
            benchmark_price="90.00",
        )
        with self.assertRaises(ValidationError) as error:
            record.full_clean()
        self.assertIn("benchmark_price", error.exception.error_dict)

    def test_import_is_private_and_audited_until_explicitly_published(self):
        batch = import_tender_csv(
            content=tender_csv(), filename="../../approved-source.csv", actor=self.user
        )
        tender = Tender.objects.get(reference="KC-DEMO-001")
        self.assertEqual(batch.source_name, "approved-source.csv")
        self.assertFalse(tender.is_published)
        self.assertEqual(AuditEvent.objects.get(action="csv_import").actor, self.user)

    def test_invalid_csv_does_not_create_partial_import(self):
        with self.assertRaises(ImportValidationError):
            import_tender_csv(
                content=tender_csv(unit_price="not-a-price"),
                filename="invalid.csv",
                actor=self.user,
            )
        self.assertEqual(Tender.objects.count(), 0)
        self.assertEqual(ImportBatch.objects.count(), 0)


class PublicServiceTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client(enforce_csrf_checks=True)
        self.data_user = User.objects.create_user(identifier="staff@example.test", password="secure-test-pass")
        self.batch = ImportBatch.objects.create(
            source_name="approved.csv",
            sha256="a" * 64,
            imported_by=self.data_user,
            row_count=1,
        )
        self.tender = Tender.objects.create(
            reference="PUBLIC-001",
            entity="Kisii County",
            county="Kisii",
            item="Laptop computer",
            specification="16 GB RAM",
            category="Electronics",
            supplier="Example Supplier",
            unit="each",
            currency="KES",
            unit_price="72000.00",
            quantity="10",
            procurement_status="Awarded",
            published_on=date(2026, 9, 10),
            benchmark_price="68000.00",
            benchmark_source="Approved quotation register",
            benchmark_observed_on=date(2026, 8, 20),
            benchmark_region="Kisii",
            import_batch=self.batch,
        )

    def _populate_ai_group(self, prices, entities, specifications=None, *, published=True):
        Tender.objects.filter(reference__startswith="AI-TEST-").delete()
        specifications = specifications or ["16 GB RAM"] * len(prices)
        self.tender.entity = entities[0]
        self.tender.unit_price = prices[0]
        self.tender.specification = specifications[0]
        self.tender.is_published = published
        self.tender.save(update_fields=(
            "entity", "unit_price", "specification", "is_published",
        ))
        records = [
            Tender(
                reference=f"AI-TEST-{index}",
                entity=entity,
                county="Kisii",
                item="Laptop computer",
                specification=specification,
                category="Electronics",
                unit="each",
                currency="KES",
                unit_price=price,
                quantity="1",
                procurement_status="Awarded",
                published_on=date(2026, 9, 10),
                import_batch=self.batch,
                is_published=published,
            )
            for index, (price, entity, specification) in enumerate(
                zip(prices[1:], entities[1:], specifications[1:]),
                start=2,
            )
        ]
        Tender.objects.bulk_create(records)

    def test_unpublished_data_is_never_returned_by_public_api(self):
        response = self.client.get("/api/dashboard/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["tender_count"], 0)
        self.tender.is_published = True
        self.tender.save(update_fields=("is_published",))
        response = self.client.get("/api/dashboard/")
        self.assertEqual(response.json()["tender_count"], 1)
        public_tender = response.json()["tenders"][0]
        self.assertEqual(public_tender["variance_pct"], 5.9)
        self.assertNotIn("supplier", public_tender)

    def test_dashboard_pages_large_registers_and_reports_full_counts(self):
        Tender.objects.filter(pk=self.tender.pk).update(is_published=True)
        additional = [
            Tender(
                reference=f"PUBLIC-{number:03}",
                entity=f"Entity {number}",
                county="Kisii",
                item=f"Item {number}",
                specification=f"Spec {number}",
                category="General",
                unit="each",
                currency="KES",
                unit_price="100.00",
                quantity="1",
                procurement_status="Awarded",
                published_on=date(2026, 9, 10),
                import_batch=self.batch,
                is_published=True,
            )
            for number in range(2, 28)
        ]
        Tender.objects.bulk_create(additional)
        first_page = self.client.get("/api/dashboard/").json()
        second_page = self.client.get("/api/dashboard/?page=2").json()
        self.assertEqual(first_page["tender_count"], 27)
        self.assertEqual(first_page["page_count"], 2)
        self.assertEqual(len(first_page["tenders"]), 25)
        self.assertEqual(len(second_page["tenders"]), 2)
        self.assertEqual(self.client.get("/api/dashboard/?page=0").status_code, 400)

    def test_cross_entity_comparison_requires_matching_specification(self):
        self.tender.is_published = True
        self.tender.save(update_fields=("is_published",))
        Tender.objects.create(
            reference="PUBLIC-002",
            entity="Ministry of Education",
            county="National",
            item="Laptop computer",
            specification="16 GB RAM",
            category="Electronics",
            unit="each",
            currency="KES",
            unit_price="82000.00",
            quantity="5",
            procurement_status="Awarded",
            published_on=date(2026, 9, 11),
            import_batch=self.batch,
            is_published=True,
        )
        response = self.client.get("/api/dashboard/").json()
        self.assertEqual(response["comparisons"][0]["range"], "10000.00")
        self.assertEqual(len(response["comparisons"][0]["records"]), 2)

    def test_price_signal_count_matches_unrounded_thresholds(self):
        self.tender.is_published = True
        self.tender.unit_price = "84999.99"
        self.tender.save(update_fields=("is_published", "unit_price"))
        response = self.client.get("/api/dashboard/").json()
        self.assertEqual(response["signals_to_review"], 0)
        self.assertEqual(response["tenders"][0]["review_level"], "Within range")
        self.tender.unit_price = "85000.00"
        self.tender.save(update_fields=("unit_price",))
        response = self.client.get("/api/dashboard/").json()
        self.assertEqual(response["signals_to_review"], 1)
        self.assertEqual(response["tenders"][0]["review_level"], "Check")

    def test_ai_review_flags_a_high_price_outlier_among_exact_comparables(self):
        self._populate_ai_group(
            [100, 105, 98, 102, 300],
            [
                "Kisii County",
                "Ministry of Health",
                "KEMSA",
                "Ministry of Education",
                "KURA",
            ],
        )
        response = self.client.get("/api/dashboard/").json()
        tenders = {record["reference"]: record for record in response["tenders"]}

        self.assertEqual(response["ai_signals_to_review"], 1)
        signal = tenders["AI-TEST-5"]["ai_signal"]
        self.assertEqual(signal["comparable_records"], 5)
        self.assertEqual(signal["comparable_entities"], 5)
        self.assertGreater(signal["variance_pct"], 25)
        self.assertIsNone(tenders["PUBLIC-001"]["ai_signal"])

    def test_ai_review_requires_five_records_and_three_entities(self):
        self._populate_ai_group(
            [100, 100, 100, 300],
            ["Kisii County", "Ministry of Health", "KEMSA", "KURA"],
        )
        response = self.client.get("/api/dashboard/").json()
        self.assertEqual(response["ai_signals_to_review"], 0)

        cache.clear()
        self._populate_ai_group(
            [100, 100, 100, 100, 300],
            ["Kisii County", "Kisii County", "KEMSA", "KEMSA", "Kisii County"],
        )
        response = self.client.get("/api/dashboard/").json()
        self.assertEqual(response["ai_signals_to_review"], 0)

    def test_ai_review_does_not_compare_different_specifications(self):
        self._populate_ai_group(
            [100, 100, 100, 100, 300],
            [
                "Kisii County",
                "Ministry of Health",
                "KEMSA",
                "Ministry of Education",
                "KURA",
            ],
            specifications=["16 GB RAM", "16 GB RAM", "16 GB RAM", "16 GB RAM", "32 GB RAM"],
        )
        response = self.client.get("/api/dashboard/").json()
        self.assertEqual(response["ai_signals_to_review"], 0)

    def test_anonymous_report_is_private_and_requires_csrf(self):
        report_data = {
            "category": "work",
            "tender_reference": "",
            "description": "Work at the site appears incomplete.",
        }
        response = self.client.post(
            "/api/reports/",
            data=json.dumps(report_data),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)
        self.client.get("/")
        token = self.client.cookies["csrftoken"].value
        response = self.client.post(
            "/api/reports/",
            data=json.dumps(report_data),
            content_type="application/json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(CitizenReport.objects.count(), 1)
        self.assertEqual(AuditEvent.objects.get(action="citizen_report_submitted").metadata["category"], "work")
        self.assertEqual(self.client.get("/api/reports/").status_code, 405)
        self.assertEqual(self.client.get("/admin/procurement/citizenreport/").status_code, 302)

    def test_report_rejects_fields_that_could_collect_identity(self):
        self.client.get("/")
        token = self.client.cookies["csrftoken"].value
        response = self.client.post(
            "/api/reports/",
            data=json.dumps({
                "category": "other",
                "description": "Please review.",
                "email": "person@example.test",
            }),
            content_type="application/json",
            HTTP_X_CSRFTOKEN=token,
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(CitizenReport.objects.count(), 0)

    def test_citizen_report_submissions_are_rate_limited(self):
        self.client.get("/")
        token = self.client.cookies["csrftoken"].value
        body = json.dumps({
            "category": "other",
            "description": "Please review this observation.",
        })
        statuses = [
            self.client.post(
                "/api/reports/",
                data=body,
                content_type="application/json",
                HTTP_X_CSRFTOKEN=token,
                REMOTE_ADDR="192.0.2.14",
            ).status_code
            for _ in range(6)
        ]
        self.assertEqual(statuses, [201, 201, 201, 201, 201, 429])


class StaffWorkflowTests(TestCase):
    def test_staff_can_sign_in_and_open_import_workspace(self):
        cache.clear()
        user = User.objects.create_user(
            identifier="staff-portal@example.test",
            password="secure-test-pass",
            is_staff=True,
            is_active=True,
        )
        from django.contrib.auth.models import Permission

        user.user_permissions.add(
            Permission.objects.get(content_type__app_label="procurement", codename="import_tender")
        )
        client = Client()
        response = client.post(
            "/staff/login/",
            {"username": user.identifier, "password": "secure-test-pass"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/staff/")
        workspace = client.get("/staff/")
        self.assertEqual(workspace.status_code, 200)
        self.assertTemplateUsed(workspace, "procurement/staff_workspace.html")
        self.assertContains(workspace, user.identifier)
        self.assertContains(workspace, "Import approved data")
        self.assertNotContains(workspace, "Report workflow")
        self.assertEqual(client.get("/staff/imports/").status_code, 200)

    def test_report_reviewer_workspace_shows_counts_without_report_text(self):
        from django.contrib.auth.models import Permission

        user = User.objects.create_user(
            identifier="report-reviewer@example.test",
            password="secure-test-pass",
            is_staff=True,
            is_active=True,
        )
        user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="procurement",
            codename__in=("view_citizenreport", "change_citizenreport"),
        ))
        CitizenReport.objects.create(
            category=CitizenReport.Category.OTHER,
            description="Private details for authorized report review.",
        )
        client = Client()
        client.force_login(user)

        response = client.get("/staff/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Report workflow")
        self.assertEqual(response.context["reports_awaiting_review"], 1)
        self.assertNotContains(response, "Private details for authorized report review.")
        self.assertNotContains(response, "Total tender records")

    def test_publisher_workspace_lists_real_pending_tenders(self):
        from django.contrib.auth.models import Permission

        user = User.objects.create_user(
            identifier="tender-publisher@example.test",
            password="secure-test-pass",
            is_staff=True,
            is_active=True,
        )
        user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="procurement",
            codename__in=("view_tender", "change_tender", "publish_tender"),
        ))
        batch = ImportBatch.objects.create(
            source_name="review.csv",
            sha256="b" * 64,
            imported_by=user,
            row_count=1,
        )
        Tender.objects.create(
            reference="WORKSPACE-PENDING-001",
            entity="Kisii County",
            county="Kisii",
            item="Laptop computer",
            specification="16 GB RAM",
            category="Electronics",
            unit="each",
            currency="KES",
            unit_price="100.00",
            quantity="1",
            procurement_status="Awarded",
            published_on=date(2026, 9, 10),
            import_batch=batch,
        )
        client = Client()
        client.force_login(user)

        response = client.get("/staff/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Pending tender records")
        self.assertContains(response, "WORKSPACE-PENDING-001")
        self.assertContains(response, "is_published__exact=0")

    def test_csv_import_requires_staff_permission(self):
        user = User.objects.create_user(
            identifier="staff-importer@example.test",
            password="secure-test-pass",
            is_staff=True,
            is_active=True,
        )
        client = Client()
        client.force_login(user)
        upload = SimpleUploadedFile("approved.csv", tender_csv(), content_type="text/csv")
        response = client.post("/staff/imports/", {"file": upload})
        self.assertEqual(response.status_code, 403)

    def test_permitted_staff_can_import_but_records_are_not_public(self):
        user = User.objects.create_user(
            identifier="authorized-importer@example.test",
            password="secure-test-pass",
            is_staff=True,
            is_active=True,
        )
        from django.contrib.auth.models import Permission

        user.user_permissions.add(
            Permission.objects.get(content_type__app_label="procurement", codename="import_tender")
        )
        client = Client()
        client.force_login(user)
        upload = SimpleUploadedFile("approved.csv", tender_csv(), content_type="text/csv")
        response = client.post("/staff/imports/", {"file": upload})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/staff/imports/")
        tender = Tender.objects.get(reference="KC-DEMO-001")
        self.assertFalse(tender.is_published)
