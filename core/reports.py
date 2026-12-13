"""Analytics dashboard and CSV exports (FR13, FR15 in the report)."""
import csv
from datetime import date

from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import render

from .analytics import build_dashboard, filtered_requests, parse_filters
from .models import PurchaseRequest, Supplier
from .navigation import role_required
from .views import _log

REPORT_ROLES = ("Line Manager", "Procurement", "Finance / Exec", "Admin")


def _safe(value):
    """Neutralise spreadsheet formula injection: a cell starting with = + - @ is prefixed with '."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _query_string(request):
    keep = {k: v for k, v in request.GET.items() if k in ("date_from", "date_to", "department", "category", "supplier") and v}
    return "&".join(f"{k}={v}" for k, v in keep.items())


@role_required(*REPORT_ROLES)
def analytics_dashboard(request):
    filters = parse_filters(request.GET)
    data = build_dashboard(filters)
    all_reqs = PurchaseRequest.objects
    ctx = {
        "d": data,
        "filters": filters,
        "request_get": request.GET,
        "departments": sorted(set(all_reqs.values_list("department", flat=True))),
        "categories": sorted(set(all_reqs.values_list("category", flat=True))),
        "suppliers": Supplier.objects.order_by("name"),
        "qs": _query_string(request),
    }
    return render(request, "reports/dashboard.html", ctx)


@role_required(*REPORT_ROLES)
def export_requests_csv(request):
    """Request register export; honours the same filters as the dashboard so figures reconcile."""
    qs = filtered_requests(parse_filters(request.GET)).select_related("selected_supplier").order_by("code")
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="request_register_{date.today():%Y%m%d}.csv"'
    w = csv.writer(response)
    w.writerow(["Code", "Title", "Category", "Department", "Requester", "Quantity", "Estimated cost (AUD)",
                "Status", "Needs Finance approval", "Selected supplier", "Created", "Submitted", "Decided"])
    for pr in qs.iterator():
        w.writerow([
            _safe(pr.code), _safe(pr.title), _safe(pr.category), _safe(pr.department), _safe(pr.requester_name),
            pr.quantity, pr.estimated_cost, pr.get_status_display(), "Yes" if pr.requires_finance_approval else "No",
            _safe(pr.selected_supplier.name if pr.selected_supplier else ""),
            pr.created_at.strftime("%Y-%m-%d %H:%M"),
            pr.submitted_at.strftime("%Y-%m-%d %H:%M") if pr.submitted_at else "",
            pr.decided_at.strftime("%Y-%m-%d %H:%M") if pr.decided_at else "",
        ])
    _log(request, "Exported request register", "CSV", f"{qs.count()} rows")
    return response


@role_required(*REPORT_ROLES)
def export_supplier_summary_csv(request):
    """Supplier evaluation summary: quotations, average weighted score (1-5) and wins."""
    suppliers = (
        Supplier.objects.annotate(
            quote_count=Count("quotations", distinct=True),
            wins=Count("quotations", filter=Q(quotations__is_selected=True), distinct=True),
        )
        .prefetch_related("quotations__purchase_request__quotations")
        .order_by("name")
    )
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="supplier_evaluation_{date.today():%Y%m%d}.csv"'
    w = csv.writer(response)
    w.writerow(["Supplier", "ABN", "Category", "Status", "Default lead time (days)", "Quotations",
                "Times selected", "Average weighted score (1-5)"])
    for s in suppliers:
        w.writerow([_safe(s.name), _safe(s.abn), _safe(s.category), s.get_status_display(),
                    s.default_lead_time_days, s.quote_count, s.wins,
                    s.average_score if s.average_score is not None else ""])
    _log(request, "Exported supplier evaluation summary", "CSV", f"{suppliers.count()} suppliers")
    return response
