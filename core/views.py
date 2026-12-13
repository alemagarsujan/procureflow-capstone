from decimal import Decimal
from django.utils import timezone
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Sum, Q
from django.shortcuts import get_object_or_404, redirect, render
from . import workflow
from .forms import DeliveryRatingForm, PurchaseRequestForm, QuotationForm, SupplierForm
from .models import AuditLog, PurchaseRequest, Quotation, Supplier
from .workflow import WorkflowError
from .navigation import role_required


def _log(request, action, target, notes=""):
    groups = list(request.user.groups.values_list("name", flat=True))
    role = groups[0] if groups else "User"
    actor = request.user.get_full_name() or request.user.username
    AuditLog.objects.create(actor=actor, role=role, action=action, target=target, notes=notes)


@login_required
def dashboard(request):
    groups = set(request.user.groups.values_list("name", flat=True))
    if "Procurement" in groups:
        return redirect("quotation_list")
    if "Line Manager" in groups or "Finance / Exec" in groups:
        return redirect("approval_queue")
    if "Admin" in groups:
        return redirect("supplier_list")
    return redirect("my_requests")


@role_required("Requester", "Line Manager", "Procurement", "Finance / Exec")
def my_requests(request):
    qs = PurchaseRequest.objects.all()
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "").strip()
    category = request.GET.get("category", "").strip()
    department = request.GET.get("department", "").strip()

    if q:
        qs = qs.filter(Q(code__icontains=q) | Q(title__icontains=q))
    if status:
        # a comma list lets the dashboard drill into "approved spend" (APPROVED,ORDERED,COMPLETED)
        qs = qs.filter(status__in=[s for s in status.split(",") if s])
    if category:
        qs = qs.filter(category=category)
    if department:
        qs = qs.filter(department=department)

    all_reqs = PurchaseRequest.objects.all()
    total_count = all_reqs.count()
    awaiting_count = all_reqs.filter(status="SUBMITTED").count()
    approved_count = all_reqs.filter(status__in=["APPROVED", "ORDERED", "COMPLETED"]).count()
    month_spend = all_reqs.filter(status__in=["APPROVED", "ORDERED", "COMPLETED"]).aggregate(s=Sum("estimated_cost"))["s"] or Decimal("0")

    categories = sorted(set(PurchaseRequest.objects.values_list("category", flat=True)))
    return render(
        request,
        "procurement/my_requests.html",
        {
            "requests": qs,
            "total_count": total_count,
            "awaiting_count": awaiting_count,
            "approved_count": approved_count,
            "month_spend": month_spend,
            "categories": categories,
            "status_choices": PurchaseRequest.STATUS_CHOICES,
        },
    )


@role_required("Requester", "Line Manager", "Procurement", "Finance / Exec")
def request_create(request):
    if request.method == "POST":
        form = PurchaseRequestForm(request.POST)
        if form.is_valid():
            pr = form.save(commit=False)
            next_num = 1043 + PurchaseRequest.objects.count()
            pr.code = f"PR-{next_num}"
            pr.created_by = request.user
            pr.requester_name = request.user.get_full_name() or request.user.username
            action = request.POST.get("action", "submit")
            pr.status = "DRAFT" if action == "draft" else "SUBMITTED"
            if pr.status == "SUBMITTED":
                pr.submitted_at = timezone.now()
            uploaded_note = request.POST.get("attachment_label", "").strip()
            if uploaded_note:
                pr.attachment_names = uploaded_note
            pr.save()
            _log(
                request,
                "Saved draft request" if pr.status == "DRAFT" else "Submitted purchase request",
                f"{pr.code} ({pr.title})",
                f"Estimated cost: ${pr.estimated_cost:,.2f} AUD",
            )
            messages.success(
                request,
                f"{pr.code} saved as draft." if pr.status == "DRAFT" else f"{pr.code} submitted for Line Manager approval.",
            )
            return redirect("my_requests")
    else:
        form = PurchaseRequestForm(initial={"quantity": 1})
    return render(request, "procurement/request_form.html", {"form": form})


@role_required("Line Manager", "Finance / Exec", "Admin")
def approval_queue(request):
    """Requests waiting for THIS user's decision: the Line Manager sees stage-1 requests, Finance sees stage-2.
    Admin sees everything that is pending (read-only: Admin cannot decide)."""
    groups = set(request.user.groups.values_list("name", flat=True))
    qs = PurchaseRequest.objects.filter(status="SUBMITTED").prefetch_related("approvals")
    q = request.GET.get("q", "").strip()
    dept = request.GET.get("dept", "").strip()
    flag = request.GET.get("flag", "").strip()

    if q:
        qs = qs.filter(Q(code__icontains=q) | Q(requester_name__icontains=q) | Q(title__icontains=q))
    if dept:
        qs = qs.filter(department=dept)
    if flag:
        qs = qs.filter(sla_flag=flag)

    def mine(pr):
        stage = workflow.current_stage(pr)
        pr.stage_label = workflow.STAGE_LABEL.get(stage, "")
        if "Admin" in groups and not ({"Line Manager", "Finance / Exec"} & groups):
            return True
        return stage is not None and workflow.STAGE_GROUP[stage] in groups and not workflow.is_own_request(request.user, pr)

    queue = [pr for pr in qs if mine(pr)]
    pending_count = len(queue)
    overdue_count = sum(1 for pr in queue if pr.sla_flag == "OVERDUE")
    total_value = sum((pr.estimated_cost for pr in queue), Decimal("0"))
    departments = sorted(set(PurchaseRequest.objects.values_list("department", flat=True)))

    from .analytics import build_dashboard, parse_filters  # real turnaround figure (no hard-coded number)
    avg_days = build_dashboard(parse_filters({}))["avg_turnaround_days"]

    return render(
        request,
        "procurement/approval_queue.html",
        {
            "queue": queue,
            "pending_count": pending_count,
            "overdue_count": overdue_count,
            "total_value": total_value,
            "departments": departments,
            "avg_turnaround_days": avg_days,
        },
    )


@login_required
def request_detail(request, code):
    pr = get_object_or_404(PurchaseRequest, code=code)
    groups = set(request.user.groups.values_list("name", flat=True))
    attachments = [a.strip() for a in (pr.attachment_names or "").split(",") if a.strip()]
    rating_form = DeliveryRatingForm()

    if request.method == "POST":
        action = request.POST.get("action", "decide")
        try:
            if action == "decide":
                pr = workflow.decide(request.user, code, request.POST.get("decision"), request.POST.get("comment", ""))
                messages.success(request, f"{pr.code} marked as {pr.get_status_display()}."
                                 if pr.status != "SUBMITTED" else f"{pr.code} approved by you; it now needs Finance approval.")
                if pr.status == "SUBMITTED":   # first stage done, Finance still to decide: show the timeline
                    return redirect("request_detail", code=pr.code)
                return redirect("approval_queue")
            if action == "resubmit":
                pr = workflow.resubmit(request.user, code)
                messages.success(request, f"{pr.code} resubmitted for approval.")
                return redirect("request_detail", code=pr.code)
            if action == "deliver":
                if not ({"Procurement", "Admin"} & groups):
                    raise PermissionDenied("Only Procurement can confirm delivery.")
                rating_form = DeliveryRatingForm(request.POST)
                if rating_form.is_valid():
                    data = dict(rating_form.cleaned_data)
                    comment = data.pop("comment")
                    pr, ev = workflow.confirm_delivery(request.user, code, data, comment)
                    messages.success(request, f"{pr.code} completed. Supplier rated {ev.score_out_of_100}/100.")
                    return redirect("request_detail", code=pr.code)
        except WorkflowError as exc:
            messages.error(request, str(exc))
        pr = get_object_or_404(PurchaseRequest, code=code)

    stage = workflow.current_stage(pr)
    can_decide, block_reason = False, ""
    if stage:
        try:
            workflow.check_can_decide(request.user, pr)
            can_decide = True
        except WorkflowError as exc:
            block_reason = str(exc)
    timeline = []
    for a in pr.approvals.filter(submission_round=pr.submission_round):
        timeline.append(a)
    return render(
        request,
        "procurement/request_detail.html",
        {
            "pr": pr,
            "attachments": attachments,
            "stage": stage,
            "stage_label": workflow.STAGE_LABEL.get(stage, ""),
            "route_text": workflow.describe_route(pr),
            "can_decide": can_decide,
            "block_reason": block_reason,
            "approvals": timeline,
            "history": pr.approvals.all(),
            "manager_done": any(a.stage == "MANAGER" and a.decision == "APPROVED" for a in timeline),
            "finance_done": any(a.stage == "FINANCE" and a.decision == "APPROVED" for a in timeline),
            "can_resubmit": pr.status == "RETURNED" and workflow.is_own_request(request.user, pr),
            "can_deliver": pr.status == "ORDERED" and bool({"Procurement", "Admin"} & groups),
            "rating_form": rating_form,
            "evaluation": getattr(pr, "evaluation", None),
        },
    )


@role_required("Procurement", "Admin")
def supplier_list(request):
    qs = Supplier.objects.all()
    q = request.GET.get("q", "").strip()
    category = request.GET.get("category", "").strip()
    status = request.GET.get("status", "").strip()

    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(abn__icontains=q) | Q(contact_email__icontains=q))
    if category:
        qs = qs.filter(category=category)
    if status:
        qs = qs.filter(status=status)

    all_sup = Supplier.objects.all()
    categories = sorted(set(all_sup.values_list("category", flat=True)))
    return render(
        request,
        "suppliers/supplier_list.html",
        {
            "suppliers": qs,
            "total_suppliers": all_sup.count(),
            "active_count": all_sup.filter(status="ACTIVE").count(),
            "probation_count": all_sup.filter(status="PROBATION").count(),
            "inactive_count": all_sup.filter(status="INACTIVE").count(),
            "categories": categories,
            "status_choices": Supplier.STATUS_CHOICES,
        },
    )


@role_required("Procurement", "Admin")
def supplier_create(request):
    if request.method == "POST":
        form = SupplierForm(request.POST)
        if form.is_valid():
            sup = form.save()
            _log(request, "Added supplier", sup.name, f"Category: {sup.category}, Status: {sup.status}")
            messages.success(request, f"Supplier '{sup.name}' added to directory.")
            return redirect("supplier_list")
    else:
        form = SupplierForm()
    return render(request, "suppliers/supplier_form.html", {"form": form, "is_edit": False})


@role_required("Procurement", "Admin")
def supplier_edit(request, pk):
    sup = get_object_or_404(Supplier, pk=pk)
    if request.method == "POST":
        form = SupplierForm(request.POST, instance=sup)
        if form.is_valid():
            changed = list(form.changed_data)
            sup = form.save()
            if changed:
                _log(request, "Edited supplier", sup.name, "Changed fields: " + ", ".join(changed))
                messages.success(request, f"Supplier '{sup.name}' updated.")
            else:
                messages.info(request, "No changes were made.")
            return redirect("supplier_list")
    else:
        form = SupplierForm(instance=sup)
    return render(request, "suppliers/supplier_form.html", {"form": form, "is_edit": True, "supplier": sup})


@role_required("Procurement", "Admin")
def supplier_status(request, pk):
    sup = get_object_or_404(Supplier, pk=pk)
    if request.method != "POST":
        return redirect("supplier_list")
    new_status = request.POST.get("status", "")
    valid = {value for value, _ in Supplier.STATUS_CHOICES}
    if new_status not in valid:
        messages.error(request, "Invalid supplier status.")
    elif new_status == sup.status:
        messages.info(request, f"{sup.name} is already {sup.get_status_display()}.")
    else:
        old_label = sup.get_status_display()
        sup.status = new_status
        sup.save(update_fields=["status"])
        _log(request, "Changed supplier status", sup.name, f"{old_label} -> {sup.get_status_display()}")
        messages.success(request, f"{sup.name} is now {sup.get_status_display()}.")
    return redirect("supplier_list")


@role_required("Procurement", "Admin")
def quotation_scorecard(request):
    """Compare quotations for one request, add quotations, and award the order (needs 2+ quotes)."""
    candidates = list(
        PurchaseRequest.objects.filter(Q(status="APPROVED") | Q(quotations__isnull=False)).distinct()
        .prefetch_related("quotations").order_by("-id")
    )
    candidates.sort(key=lambda r: (r.status != "APPROVED" or not r.quotations.all(), r.status != "APPROVED"))
    req_code = request.GET.get("pr", "").strip()
    pr = next((r for r in candidates if r.code == req_code), None) or (candidates[0] if candidates else None)

    quotation_form = QuotationForm(purchase_request=pr)
    if request.method == "POST" and pr:
        action = request.POST.get("action", "award")
        try:
            if action == "add_quote":
                quotation_form = QuotationForm(request.POST, purchase_request=pr)
                if quotation_form.is_valid():
                    q = workflow.add_quotation(request.user, pr, {
                        k: v for k, v in quotation_form.cleaned_data.items()})
                    messages.success(request, f"Quotation from {q.supplier.name} added to {pr.code}.")
                    return redirect(f"{request.path}?pr={pr.code}")
            else:
                pr, chosen = workflow.award(request.user, pr.code, request.POST.get("selected_quote_id"),
                                            request.POST.get("deviation_reason", ""))
                messages.success(request, f"Supplier {chosen.supplier.name} confirmed for {pr.code} (Status -> Ordered).")
                return redirect("request_detail", code=pr.code)   # next step: confirm delivery
        except WorkflowError as exc:
            messages.error(request, str(exc))
        pr = PurchaseRequest.objects.get(pk=pr.pk)

    quotations = list(pr.quotations.select_related("supplier").all()) if pr else []
    quotations_sorted = sorted(quotations, key=lambda q: q.weighted_total, reverse=True)
    return render(
        request,
        "suppliers/quotation_scorecard.html",
        {
            "pr": pr,
            "quotations": quotations_sorted,
            "top_quote": quotations_sorted[0] if quotations_sorted else None,
            "requests_with_quotes": candidates,
            "quotation_form": quotation_form,
            "min_quotes": workflow.MIN_QUOTATIONS,
            "can_order": bool(pr and pr.status == "APPROVED" and len(quotations_sorted) >= workflow.MIN_QUOTATIONS),
        },
    )


@role_required("Finance / Exec", "Admin")
def audit_log(request):
    logs = AuditLog.objects.all()[:50]
    return render(request, "procurement/audit_log.html", {"logs": logs})
