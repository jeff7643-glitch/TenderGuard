import hashlib
import hmac
import json
import logging
import math
from decimal import Decimal

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth.views import LoginView
from django.conf import settings
from django.core.cache import cache
from django.db import connection, transaction
from django.db.utils import DatabaseError
from django.db.models import Count, F, Max, Min, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from redis.exceptions import RedisError

from accounts.forms import IdentifierAuthenticationForm
from .ai import public_price_anomalies
from .models import AuditEvent, CitizenReport, ImportBatch, Tender
from .services import ImportValidationError, MAX_IMPORT_BYTES, import_tender_csv

REPORT_MAX_BYTES = 10_000
REPORT_MAX_LENGTH = 2_000
REPORT_CATEGORIES = {value for value, _label in CitizenReport.Category.choices}
logger = logging.getLogger(__name__)


@ensure_csrf_cookie
def home(request):
    return render(request, "procurement/home.html")


@require_GET
def public_tenders(request):
    page_data = _public_page(request)
    if "error" in page_data:
        return JsonResponse({"error": page_data["error"]}, status=400)
    return JsonResponse(page_data)


def _serialize_tender(tender, ai_signal=None):
    variance = None
    review_level = "No benchmark"
    if tender.benchmark_price:
        pct = ((tender.unit_price / tender.benchmark_price) - Decimal("1")) * Decimal("100")
        variance = float(pct.quantize(Decimal("0.1")))
        if pct >= Decimal("75"):
            review_level = "High review"
        elif pct >= Decimal("25"):
            review_level = "Check"
        else:
            review_level = "Within range"
    return {
        "reference": tender.reference,
        "entity": tender.entity,
        "county": tender.county or "Not specified",
        "item": tender.item,
        "specification": tender.specification,
        "category": tender.category,
        "unit": tender.unit,
        "currency": tender.currency,
        "unit_price": str(tender.unit_price),
        "quantity": str(tender.quantity),
        "status": tender.procurement_status,
        "published_on": tender.published_on.isoformat(),
        "benchmark_price": str(tender.benchmark_price) if tender.benchmark_price else None,
        "benchmark_source": tender.benchmark_source,
        "benchmark_observed_on": (
            tender.benchmark_observed_on.isoformat()
            if tender.benchmark_observed_on else None
        ),
        "benchmark_region": tender.benchmark_region,
        "variance_pct": variance,
        "review_level": review_level,
        "ai_signal": ai_signal,
    }


@require_GET
def dashboard_api(request):
    page_data = _public_page(request)
    if "error" in page_data:
        return JsonResponse({"error": page_data["error"]}, status=400)
    filtered = _filtered_public_tenders(request)
    return JsonResponse({
        **page_data,
        "entity_count": filtered.order_by().values("entity").distinct().count(),
        "signals_to_review": filtered.filter(benchmark_price__isnull=False)
        .filter(unit_price__gte=F("benchmark_price") * Decimal("1.25"))
        .count(),
        "ai_signals_to_review": filtered.filter(
            pk__in=public_price_anomalies().keys()
        ).count(),
        "comparisons": _cross_entity_comparisons(),
    })


def _filtered_public_tenders(request):
    tenders = Tender.objects.filter(is_published=True)
    search = request.GET.get("search", "").strip()[:100]
    if search:
        tenders = tenders.filter(
            Q(reference__icontains=search)
            | Q(entity__icontains=search)
            | Q(county__icontains=search)
            | Q(item__icontains=search)
            | Q(specification__icontains=search)
            | Q(category__icontains=search)
        )
    return tenders


def _public_page(request):
    try:
        page = int(request.GET.get("page", "1"))
    except ValueError:
        return {"error": "Page must be a positive whole number."}
    if page < 1:
        return {"error": "Page must be a positive whole number."}

    tenders = _filtered_public_tenders(request).order_by("-published_on", "reference")
    total = tenders.count()
    page_size = 25
    page_count = max(1, math.ceil(total / page_size))
    if page > page_count:
        return {"error": "Page is outside the available results."}
    records = tenders[(page - 1) * page_size:page * page_size]
    ai_signals = public_price_anomalies()
    return {
        "tender_count": total,
        "page": page,
        "page_count": page_count,
        "page_size": page_size,
        "tenders": [
            _serialize_tender(tender, ai_signals.get(tender.pk))
            for tender in records
        ],
    }


def _cross_entity_comparisons():
    best = (
        Tender.objects.filter(is_published=True)
        .exclude(specification="")
        .values("item", "specification", "unit", "currency")
        .annotate(
            record_count=Count("id"),
            entity_count=Count("entity", distinct=True),
            lowest=Min("unit_price"),
            highest=Max("unit_price"),
            price_range=Max("unit_price") - Min("unit_price"),
        )
        .filter(record_count__gt=1, entity_count__gt=1)
        .order_by("-price_range", "item", "specification")
        .first()
    )
    if best is None:
        return []
    same_item = Tender.objects.filter(
        is_published=True,
        item=best["item"],
        specification=best["specification"],
        unit=best["unit"],
        currency=best["currency"],
    )
    lowest = same_item.filter(unit_price=best["lowest"]).order_by("published_on", "entity").first()
    highest = same_item.filter(unit_price=best["highest"]).order_by("-published_on", "entity").first()
    records = [lowest]
    if highest.pk != lowest.pk:
        records.append(highest)
    return [{
        "item": best["item"],
        "specification": best["specification"],
        "unit": best["unit"],
        "currency": best["currency"],
        "range": format(best["price_range"], ".2f"),
        "records": [
            {
                "entity": tender.entity,
                "unit_price": str(tender.unit_price),
                "published_on": tender.published_on.isoformat(),
            }
            for tender in records
            if tender is not None
        ],
    }]

@require_GET
def health_check(request):
    try:
        connection.ensure_connection()
        cache.set("health-check", "ok", timeout=5)
        if cache.get("health-check") != "ok":
            raise RuntimeError("The shared cache did not return its health-check value.")
    except (DatabaseError, RedisError):
        logger.exception("TenderGuard health check dependency failed.")
        return JsonResponse({"status": "unavailable"}, status=503)
    return JsonResponse({"status": "ok"})


def _limited_report_request(request):
    address = request.META.get("REMOTE_ADDR", "unknown")
    if settings.TRUST_PROXY_HTTPS:
        address = request.META.get("HTTP_X_REAL_IP", address)
    digest = hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        address.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    limits = (("hour", 3600, 5), ("day", 86400, 15))
    for window, seconds, maximum in limits:
        key = f"report-rate:{window}:{digest}"
        cache.add(key, 0, timeout=seconds)
        if cache.incr(key) > maximum:
            return True
    return False


@transaction.atomic
@require_POST
def submit_report(request):
    if request.content_type != "application/json":
        return JsonResponse({"error": "Submit reports as JSON."}, status=415)
    if len(request.body) > REPORT_MAX_BYTES:
        return JsonResponse({"error": "Report request is too large."}, status=413)
    if _limited_report_request(request):
        return JsonResponse(
            {"error": "Too many submissions. Please try again later."}, status=429
        )
    try:
        payload = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({"error": "Report must contain valid JSON."}, status=400)
    if not isinstance(payload, dict) or set(payload) - {
        "category", "description", "tender_reference"
    }:
        return JsonResponse({"error": "Report fields are invalid."}, status=400)

    category = payload.get("category")
    description = payload.get("description")
    reference = payload.get("tender_reference") or None
    if not isinstance(category, str) or category not in REPORT_CATEGORIES:
        return JsonResponse({"error": "Choose a valid report category."}, status=400)
    if not isinstance(description, str) or not description.strip():
        return JsonResponse({"error": "Please describe the concern."}, status=400)
    description = description.strip()
    if len(description) > REPORT_MAX_LENGTH:
        return JsonResponse(
            {"error": f"Description must be {REPORT_MAX_LENGTH} characters or fewer."},
            status=400,
        )
    tender = None
    if reference is not None:
        if not isinstance(reference, str) or len(reference) > 80:
            return JsonResponse({"error": "Tender reference is invalid."}, status=400)
        tender = Tender.objects.filter(reference=reference, is_published=True).first()
        if tender is None:
            return JsonResponse({"error": "That published tender was not found."}, status=400)

    report = CitizenReport.objects.create(
        category=category, description=description, tender=tender
    )
    AuditEvent.objects.create(
        action="citizen_report_submitted",
        object_type="CitizenReport",
        object_id=str(report.pk),
        metadata={"category": category, "linked_tender": tender.reference if tender else None},
    )
    return JsonResponse(
        {"reference": str(report.public_reference), "status": "received"},
        status=201,
    )


class StaffLoginView(LoginView):
    template_name = "registration/login.html"
    form_class = IdentifierAuthenticationForm
    redirect_authenticated_user = True


@staff_member_required
def staff_home(request):
    user = request.user
    can_view_tenders = user.has_perm("procurement.view_tender")
    can_publish_tenders = all(
        user.has_perm(permission)
        for permission in (
            "procurement.view_tender",
            "procurement.change_tender",
            "procurement.publish_tender",
        )
    )
    can_import_tenders = user.has_perm("procurement.import_tender")
    can_view_imports = user.has_perm("procurement.view_importbatch")
    can_review_reports = user.has_perm("procurement.view_citizenreport")
    can_view_audit = user.has_perm("procurement.view_auditevent")
    context = {
        "staff_identifier": user.get_username(),
        "can_view_tenders": can_view_tenders,
        "can_publish_tenders": can_publish_tenders,
        "can_import_tenders": can_import_tenders,
        "can_view_imports": can_view_imports,
        "can_review_reports": can_review_reports,
        "can_view_audit": can_view_audit,
        "has_workspace_access": any((
            can_view_tenders,
            can_import_tenders,
            can_view_imports,
            can_review_reports,
            can_view_audit,
        )),
    }

    if can_view_tenders:
        context["tender_counts"] = Tender.objects.aggregate(
            total=Count("pk"),
            published=Count("pk", filter=Q(is_published=True)),
            unpublished=Count("pk", filter=Q(is_published=False)),
        )
        signals = public_price_anomalies()
        signal_records = Tender.objects.filter(
            is_published=True,
            pk__in=signals.keys(),
        ).order_by("-published_on", "reference")[:5]
        context["ai_signals"] = [
            {"tender": tender, "signal": signals[tender.pk]}
            for tender in signal_records
        ]
        context["ai_signal_count"] = len(signals)

    if can_publish_tenders:
        context["pending_tenders"] = Tender.objects.filter(
            is_published=False,
        ).order_by("-updated_at", "reference")[:5]

    if can_view_imports:
        context["recent_imports"] = ImportBatch.objects.select_related(
            "imported_by"
        ).order_by("-created_at")[:5]

    if can_review_reports:
        report_counts = dict(
            CitizenReport.objects.values("status")
            .annotate(total=Count("pk"))
            .values_list("status", "total")
        )
        context["report_statuses"] = [
            {"label": label, "count": report_counts.get(value, 0)}
            for value, label in CitizenReport.Status.choices
        ]
        context["reports_awaiting_review"] = (
            report_counts.get(CitizenReport.Status.RECEIVED, 0)
            + report_counts.get(CitizenReport.Status.REVIEW, 0)
        )

    if can_view_audit:
        context["recent_audit_events"] = AuditEvent.objects.select_related(
            "actor"
        ).order_by("-created_at")[:8]

    return render(request, "procurement/staff_workspace.html", context)


@staff_member_required
@require_http_methods(["GET", "POST"])
def tender_import(request):
    if not request.user.has_perm("procurement.import_tender"):
        return HttpResponse("You do not have permission to import tender records.", status=403)
    if request.method == "POST":
        upload = request.FILES.get("file")
        if upload is None:
            messages.error(request, "Choose a CSV file.")
        elif not upload.name.lower().endswith(".csv"):
            messages.error(request, "Only CSV files are accepted.")
        elif upload.size > MAX_IMPORT_BYTES:
            messages.error(request, "CSV file must be 5 MB or smaller.")
        else:
            try:
                batch = import_tender_csv(
                    content=upload.read(MAX_IMPORT_BYTES + 1),
                    filename=upload.name,
                    actor=request.user,
                )
                messages.success(
                    request,
                    f"Imported {batch.row_count} records. They remain unpublished until reviewed.",
                )
                return redirect("tender-import")
            except ImportValidationError as error:
                for detail in error.errors:
                    messages.error(request, detail)
    return render(request, "procurement/import.html")
