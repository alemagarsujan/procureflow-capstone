from decimal import Decimal
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Sum, Q
from django.shortcuts import get_object_or_404, redirect, render
from .forms import PurchaseRequestForm, SupplierForm
from .models import AuditLog, PurchaseRequest, Quotation, Supplier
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

    if q:
        qs = qs.filter(Q(code__icontains=q) | Q(title__icontains=q))
    if status:
        qs = qs.filter(status=status)
    if category:
        qs = qs.filter(category=category)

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
    qs = PurchaseRequest.objects.filter(status="SUBMITTED")
    q = request.GET.get("q", "").strip()
    dept = request.GET.get("dept", "").strip()
    flag = request.GET.get("flag", "").strip()

    if q:
        qs = qs.filter(Q(code__icontains=q) | Q(requester_name__icontains=q) | Q(title__icontains=q))
    if dept:
        qs = qs.filter(department=dept)
    if flag:
        qs = qs.filter(sla_flag=flag)

    pending_all = PurchaseRequest.objects.filter(status="SUBMITTED")
    pending_count = pending_all.count()
    overdue_count = pending_all.filter(sla_flag="OVERDUE").count()
    total_value = pending_all.aggregate(s=Sum("estimated_cost"))["s"] or Decimal("0")
    departments = sorted(set(PurchaseRequest.objects.values_list("department", flat=True)))

    return render(
        request,
        "procurement/approval_queue.html",
        {
            "queue": qs,
            "pending_count": pending_count,
            "overdue_count": overdue_count,
            "total_value": total_value,
            "departments": departments,
        },
    )


@login_required
def request_detail(request, code):
    pr = get_object_or_404(PurchaseRequest, code=code)
    attachments = [a.strip() for a in (pr.attachment_names or "").split(",") if a.strip()]

    if request.method == "POST":
        decision = request.POST.get("decision")
        comment = request.POST.get("comment", "").strip()

        if decision in {"RETURNED", "REJECTED"} and not comment:
            messages.error(request, "A comment is required to reject or return a request for changes.")
        elif decision in {"APPROVED", "RETURNED", "REJECTED"}:
            pr.status = decision
            pr.manager_comment = comment
            pr.save()
            label_map = {
                "APPROVED": "Approved purchase request",
                "RETURNED": "Returned request for changes",
                "REJECTED": "Rejected purchase request",
            }
            _log(request, label_map[decision], f"{pr.code} ({pr.title})", comment or "Approved within budget threshold.")
            messages.success(request, f"{pr.code} marked as {pr.get_status_display()}.")
            return redirect("approval_queue")

    return render(request, "procurement/request_detail.html", {"pr": pr, "attachments": attachments})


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
    # Pick request with quotations (default PR-1042)
    req_code = request.GET.get("pr", "PR-1042")
    pr = PurchaseRequest.objects.filter(code=req_code).first() or PurchaseRequest.objects.first()
    quotations = list(pr.quotations.select_related("supplier").all()) if pr else []

    # Sort descending by weighted_total so top score is rank #1
    quotations_sorted = sorted(quotations, key=lambda q: q.weighted_total, reverse=True)
    top_quote = quotations_sorted[0] if quotations_sorted else None

    if request.method == "POST" and pr:
        selected_id = request.POST.get("selected_quote_id")
        deviation_reason = request.POST.get("deviation_reason", "").strip()
        chosen = next((q for q in quotations_sorted if str(q.id) == str(selected_id)), None)

        if not chosen:
            messages.error(request, "Please select a supplier quotation before confirming.")
        elif top_quote and chosen.id != top_quote.id and not deviation_reason:
            messages.error(
                request,
                f"Deviation rule: {chosen.supplier.name} ({chosen.weighted_total}) is ranked below "
                f"{top_quote.supplier.name} ({top_quote.weighted_total}). A written justification is mandatory.",
            )
        else:
            for q in quotations_sorted:
                q.is_selected = (q.id == chosen.id)
                q.save()
            pr.selected_supplier = chosen.supplier
            pr.deviation_reason = deviation_reason
            pr.status = "ORDERED"
            pr.save()
            note = f"Selected {chosen.supplier.name} (Score: {chosen.weighted_total}/5.00, Price: ${chosen.quoted_price:,.2f})."
            if deviation_reason:
                note += f" Deviation reason: {deviation_reason}"
            _log(request, "Awarded supplier quotation", f"{pr.code} ({pr.title})", note)
            messages.success(request, f"Supplier {chosen.supplier.name} confirmed for {pr.code} (Status -> Ordered).")
            return redirect("quotation_list")

    requests_with_quotes = PurchaseRequest.objects.filter(quotations__isnull=False).distinct()
    return render(
        request,
        "suppliers/quotation_scorecard.html",
        {
            "pr": pr,
            "quotations": quotations_sorted,
            "top_quote": top_quote,
            "requests_with_quotes": requests_with_quotes,
        },
    )


@role_required("Line Manager", "Procurement", "Finance / Exec", "Admin")
def audit_log(request):
    logs = AuditLog.objects.all()[:50]
    return render(request, "procurement/audit_log.html", {"logs": logs})
