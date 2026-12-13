"""Dashboard analytics for ProcureFlow (Sujan - Database & Analytics).

Analytical workflow:  store (ORM rows) -> filter -> aggregate (DB side) -> present.
Every figure is computed with ORM aggregations so it can be traced back to the
rows behind it (see `filtered_requests`, which the dashboard drill-down and the
CSV export both reuse).
"""
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, Q, Sum
from django.utils import timezone

from .models import PurchaseRequest, Supplier

APPROVED_STATUSES = ["APPROVED", "ORDERED", "COMPLETED"]
DECIDED_STATUSES = ["APPROVED", "REJECTED", "RETURNED", "ORDERED", "COMPLETED"]
FINANCE_THRESHOLD = Decimal("5000.00")  # second approval above this (FR5 in the report)


def _parse_date(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def parse_filters(params):
    """Clean the GET parameters; invalid values are ignored rather than raising."""
    return {
        "date_from": _parse_date(params.get("date_from")),
        "date_to": _parse_date(params.get("date_to")),
        "department": (params.get("department") or "").strip(),
        "category": (params.get("category") or "").strip(),
        "supplier": (params.get("supplier") or "").strip(),
    }


def filtered_requests(filters):
    """Base queryset behind every dashboard figure (drafts are not 'requested' yet)."""
    qs = PurchaseRequest.objects.exclude(status="DRAFT")
    tz = timezone.get_current_timezone()
    if filters["date_from"]:
        qs = qs.filter(created_at__gte=datetime.combine(filters["date_from"], time.min, tzinfo=tz))
    if filters["date_to"]:
        qs = qs.filter(created_at__lt=datetime.combine(filters["date_to"] + timedelta(days=1), time.min, tzinfo=tz))
    if filters["department"]:
        qs = qs.filter(department=filters["department"])
    if filters["category"]:
        qs = qs.filter(category=filters["category"])
    if filters["supplier"].isdigit():
        qs = qs.filter(selected_supplier_id=int(filters["supplier"]))
    return qs


def _days(td):
    return round(td.total_seconds() / 86400, 1) if td else None


def _share(rows, key):
    total = sum(r[key] for r in rows) or 1
    top = max((r[key] for r in rows), default=1) or 1
    for r in rows:
        r["pct"] = round(float(r[key]) / float(total) * 100)
        r["bar"] = max(2, round(float(r[key]) / float(top) * 100))  # bar width, % of the largest row
    return rows


def build_dashboard(filters):
    qs = filtered_requests(filters)
    approved = qs.filter(status__in=APPROVED_STATUSES)

    totals = qs.aggregate(n=Count("id"), requested=Sum("estimated_cost"))
    approved_totals = approved.aggregate(n=Count("id"), spend=Sum("estimated_cost"))

    turnaround_expr = ExpressionWrapper(F("decided_at") - F("submitted_at"), output_field=DurationField())
    decided = qs.filter(status__in=DECIDED_STATUSES, submitted_at__isnull=False, decided_at__isnull=False)
    decided = decided.annotate(turnaround=turnaround_expr)
    avg_all = decided.aggregate(a=Avg("turnaround"))["a"]
    avg_under = decided.filter(estimated_cost__lte=FINANCE_THRESHOLD).aggregate(a=Avg("turnaround"))["a"]
    avg_over = decided.filter(estimated_cost__gt=FINANCE_THRESHOLD).aggregate(a=Avg("turnaround"))["a"]

    status_labels = dict(PurchaseRequest.STATUS_CHOICES)
    by_status = [
        {"status": r["status"], "label": status_labels[r["status"]], "n": r["n"]}
        for r in qs.values("status").annotate(n=Count("id")).order_by("-n")
    ]

    def spend_by(field):
        rows = list(
            approved.values(field).annotate(total=Sum("estimated_cost"), n=Count("id")).order_by("-total")
        )
        return _share([{"name": r[field], "total": r["total"], "n": r["n"]} for r in rows], "total")

    pending = qs.filter(status="SUBMITTED")
    pending_by_dept = list(
        pending.values("department").annotate(n=Count("id"), value=Sum("estimated_cost")).order_by("-n")
    )

    # Supplier scores: average weighted score of each supplier's quotations (1-5 scale)
    suppliers = (
        Supplier.objects.filter(status__in=["ACTIVE", "PROBATION"])
        .prefetch_related("quotations__purchase_request__quotations")
    )
    scored = []
    for sup in suppliers:
        score = sup.average_score
        if score is not None:
            scored.append({"id": sup.id, "name": sup.name, "category": sup.category, "status": sup.status,
                           "score": score, "quotes": len(sup.quotations.all())})
    scored.sort(key=lambda r: r["score"], reverse=True)

    return {
        "total_requests": totals["n"] or 0,
        "requested_spend": totals["requested"] or Decimal("0"),
        "approved_requests": approved_totals["n"] or 0,
        "approved_spend": approved_totals["spend"] or Decimal("0"),
        "pending_count": pending.count(),
        "pending_value": pending.aggregate(s=Sum("estimated_cost"))["s"] or Decimal("0"),
        "avg_turnaround_days": _days(avg_all),
        "avg_turnaround_under_days": _days(avg_under),
        "avg_turnaround_over_days": _days(avg_over),
        "by_status": by_status,
        "spend_by_department": spend_by("department"),
        "spend_by_category": spend_by("category"),
        "pending_by_department": pending_by_dept,
        "top_suppliers": scored[:5],
        "bottom_suppliers": list(reversed(scored[-3:])) if len(scored) > 5 else [],
        "supplier_count_scored": len(scored),
        "recent": list(qs.order_by("-created_at")[:8]),
    }
