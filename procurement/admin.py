from django.contrib import admin, messages
from django.db import transaction

from .models import AuditEvent, CitizenReport, ImportBatch, Tender


@admin.register(Tender)
class TenderAdmin(admin.ModelAdmin):
    list_display = (
        "reference", "item", "entity", "unit_price", "benchmark_price",
        "published_on", "is_published",
    )
    list_filter = ("is_published", "county", "procurement_status", "import_batch")
    search_fields = ("reference", "item", "entity", "supplier")
    readonly_fields = ("import_batch", "created_at", "updated_at", "is_published")
    actions = ("publish_selected", "unpublish_selected")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_publish_permission(self, request):
        return request.user.has_perm("procurement.publish_tender")

    @admin.action(description="Publish selected records", permissions=("publish",))
    @transaction.atomic
    def publish_selected(self, request, queryset):
        count = 0
        for tender in queryset.filter(is_published=False):
            tender.is_published = True
            tender.save(update_fields=("is_published", "updated_at"))
            AuditEvent.objects.create(
                actor=request.user,
                action="tender_published",
                object_type="Tender",
                object_id=str(tender.pk),
            )
            count += 1
        self.message_user(request, f"Published {count} tender record(s).", messages.SUCCESS)

    @admin.action(description="Unpublish selected records", permissions=("publish",))
    @transaction.atomic
    def unpublish_selected(self, request, queryset):
        count = 0
        for tender in queryset.filter(is_published=True):
            tender.is_published = False
            tender.save(update_fields=("is_published", "updated_at"))
            AuditEvent.objects.create(
                actor=request.user,
                action="tender_unpublished",
                object_type="Tender",
                object_id=str(tender.pk),
            )
            count += 1
        self.message_user(request, f"Unpublished {count} tender record(s).", messages.SUCCESS)

    def save_model(self, request, obj, form, change):
        changed_fields = list(form.changed_data)
        was_published = change and obj.is_published
        if was_published and changed_fields:
            obj.is_published = False
        with transaction.atomic():
            super().save_model(request, obj, form, change)
            if change and changed_fields:
                AuditEvent.objects.create(
                    actor=request.user,
                    action="tender_updated",
                    object_type="Tender",
                    object_id=str(obj.pk),
                    metadata={
                        "fields": changed_fields,
                        "unpublished_for_review": bool(was_published),
                    },
                )
        if was_published and changed_fields:
            self.message_user(
                request,
                "This published record was unpublished because its data changed. Review and publish it again when ready.",
                messages.WARNING,
            )


@admin.register(CitizenReport)
class CitizenReportAdmin(admin.ModelAdmin):
    list_display = ("public_reference", "category", "status", "tender", "received_at")
    list_filter = ("status", "category", "received_at")
    search_fields = ("public_reference", "description", "tender__reference")
    readonly_fields = (
        "public_reference", "tender", "category", "description", "received_at",
    )
    actions = (
        "mark_in_review",
        "mark_referred",
        "mark_closed",
    )

    def has_add_permission(self, request):
        return False

    def save_model(self, request, obj, form, change):
        previous_status = None
        if change:
            previous_status = CitizenReport.objects.only("status").get(pk=obj.pk).status
        with transaction.atomic():
            super().save_model(request, obj, form, change)
            if change and previous_status != obj.status:
                AuditEvent.objects.create(
                    actor=request.user,
                    action="citizen_report_status_changed",
                    object_type="CitizenReport",
                    object_id=str(obj.pk),
                    metadata={"status": obj.status},
                )

    @admin.action(description="Mark selected reports in review")
    @transaction.atomic
    def mark_in_review(self, request, queryset):
        self._change_report_status(request, queryset, CitizenReport.Status.REVIEW)

    @admin.action(description="Mark selected reports referred")
    @transaction.atomic
    def mark_referred(self, request, queryset):
        self._change_report_status(request, queryset, CitizenReport.Status.REFERRED)

    @admin.action(description="Close selected reports")
    @transaction.atomic
    def mark_closed(self, request, queryset):
        self._change_report_status(request, queryset, CitizenReport.Status.CLOSED)

    def _change_report_status(self, request, queryset, new_status):
        count = 0
        for report in queryset.exclude(status=new_status):
            report.status = new_status
            report.save(update_fields=("status",))
            AuditEvent.objects.create(
                actor=request.user,
                action="citizen_report_status_changed",
                object_type="CitizenReport",
                object_id=str(report.pk),
                metadata={"status": new_status},
            )
            count += 1
        self.message_user(request, f"Updated {count} report(s).", messages.SUCCESS)


@admin.register(ImportBatch)
class ImportBatchAdmin(admin.ModelAdmin):
    list_display = ("source_name", "row_count", "imported_by", "created_at")
    readonly_fields = ("source_name", "sha256", "imported_by", "row_count", "created_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(AuditEvent)
class AuditEventAdmin(admin.ModelAdmin):
    list_display = ("created_at", "actor", "action", "object_type", "object_id")
    list_filter = ("action", "object_type", "created_at")
    readonly_fields = ("actor", "action", "object_type", "object_id", "metadata", "created_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
