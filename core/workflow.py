"""Approval, ordering and delivery rules for a purchase request (the system's core business logic).

All rules live here, not in templates or views, so they are enforced on the server and can be unit-tested:
  * a request up to $5,000 needs the Line Manager; above $5,000 it also needs Finance (second approval)
  * stages run in order: Finance cannot decide before the Line Manager has approved
  * nobody approves their own request, and nobody approves two stages of the same request
  * returning or rejecting needs a comment
  * an order needs an approved request with at least two quotations
  * delivery can only be confirmed on an ordered request, and it completes the request
Every action writes an audit entry; each decision is stored in Approval with approver, comment and time.
"""
from django.db import transaction
from django.utils import timezone

from .models import Approval, AuditLog, PurchaseRequest, Quotation, SupplierEvaluation

STAGE_GROUP = {"MANAGER": "Line Manager", "FINANCE": "Finance / Exec"}
STAGE_LABEL = {"MANAGER": "Line Manager", "FINANCE": "Finance"}
MIN_QUOTATIONS = 2


class WorkflowError(Exception):
    """A rule was broken; str(error) is safe to show to the user."""


def user_groups(user):
    return set(user.groups.values_list("name", flat=True))


def log_event(user, action, target, notes=""):
    groups = sorted(user_groups(user))
    AuditLog.objects.create(actor=user.get_full_name() or user.username, role=groups[0] if groups else "User",
                            action=action, target=target, notes=notes)


def requester_user(pr):
    """The account that raised the request: created_by, or the user whose full name matches (seeded rows)."""
    if pr.created_by_id:
        return pr.created_by
    from django.contrib.auth import get_user_model
    name = (pr.requester_name or "").strip().lower()
    if not name:
        return None
    for u in get_user_model().objects.all():
        if (u.get_full_name() or "").strip().lower() == name:
            return u
    return None


def required_stages(pr):
    """Normal route: Line Manager, plus Finance above $5,000.
    Escalation so a request never gets stuck: a Line Manager's own request goes straight to Finance
    (any amount); a Finance user's own request goes to the Line Manager only."""
    groups = user_groups(requester_user(pr)) if requester_user(pr) else set()
    if "Line Manager" in groups:
        return ["FINANCE"]
    if "Finance / Exec" in groups:
        return ["MANAGER"]
    return ["MANAGER", "FINANCE"] if pr.requires_finance_approval else ["MANAGER"]


def describe_route(pr):
    stages = required_stages(pr)
    names = " then ".join(STAGE_LABEL[s] for s in stages)
    if stages == ["FINANCE"]:
        return "Raised by a Line Manager, so it goes straight to Finance for approval."
    if len(stages) == 2:
        return f"Two approvals needed (amount > $5,000): {names}."
    if pr.requires_finance_approval:
        return "Raised by Finance, so the Line Manager approves it."
    return "One approval needed (amount \u2264 $5,000): Line Manager."


def approved_stages(pr):
    return {a.stage for a in pr.approvals.all() if a.decision == "APPROVED" and a.submission_round == pr.submission_round}


def current_stage(pr):
    """The stage waiting for a decision, or None when the request is not awaiting approval."""
    if pr.status != "SUBMITTED":
        return None
    done = approved_stages(pr)
    return next((s for s in required_stages(pr) if s not in done), None)


def is_own_request(user, pr):
    if pr.created_by_id and pr.created_by_id == user.id:
        return True
    return bool(pr.requester_name) and pr.requester_name.strip().lower() == (user.get_full_name() or "").strip().lower()


def check_can_decide(user, pr):
    """Return the stage this user may decide, or raise WorkflowError saying why not."""
    stage = current_stage(pr)
    if stage is None:
        raise WorkflowError("This request is not waiting for an approval decision.")
    if is_own_request(user, pr):
        raise WorkflowError("You cannot approve your own request.")
    if STAGE_GROUP[stage] not in user_groups(user):
        raise WorkflowError(f"The next decision must come from {STAGE_LABEL[stage]}; your role cannot decide this request.")
    if pr.approvals.filter(approver=user, submission_round=pr.submission_round).exists():
        raise WorkflowError("You have already decided this request; a different person must make the next decision.")
    return stage


def decide(user, request_code, decision, comment=""):
    """Record an approval decision. Locks the row so two people cannot decide the same stage at once."""
    comment = (comment or "").strip()
    if decision not in {"APPROVED", "RETURNED", "REJECTED"}:
        raise WorkflowError("Unknown decision.")
    if decision in {"RETURNED", "REJECTED"} and not comment:
        raise WorkflowError("A comment is required to reject or return a request for changes.")
    with transaction.atomic():
        pr = PurchaseRequest.objects.select_for_update().get(code=request_code)
        stage = check_can_decide(user, pr)
        Approval.objects.create(purchase_request=pr, stage=stage, decision=decision, approver=user,
                                approver_name=user.get_full_name() or user.username, comment=comment,
                                submission_round=pr.submission_round)
        now = timezone.now()
        if decision == "APPROVED":
            if current_stage(pr) is None:  # approvals are now complete
                pr.status = "APPROVED"
                pr.decided_at = now
        else:
            pr.status = decision
            pr.decided_at = now
        pr.manager_comment = comment or pr.manager_comment
        pr.save()
        label = {"APPROVED": "Approved", "RETURNED": "Returned", "REJECTED": "Rejected"}[decision]
        notes = f"{STAGE_LABEL[stage]} stage. {comment}".strip()
        if decision == "APPROVED" and pr.status == "SUBMITTED":
            notes += f" Waiting for {STAGE_LABEL[current_stage(pr)]} approval."
        log_event(user, f"{label} purchase request", f"{pr.code} ({pr.title})", notes)
    return pr


def resubmit(user, request_code):
    with transaction.atomic():
        pr = PurchaseRequest.objects.select_for_update().get(code=request_code)
        if pr.status != "RETURNED":
            raise WorkflowError("Only a returned request can be resubmitted.")
        if not is_own_request(user, pr):
            raise WorkflowError("Only the requester can resubmit this request.")
        pr.status = "SUBMITTED"
        pr.submission_round += 1
        pr.submitted_at = timezone.now()
        pr.decided_at = None
        pr.save()
        log_event(user, "Resubmitted purchase request", f"{pr.code} ({pr.title})", f"Round {pr.submission_round}")
    return pr


def award(user, request_code, quotation_id, deviation_reason=""):
    """Select a supplier and order. Needs an approved request, 2+ quotations and a reason if not the top score."""
    deviation_reason = (deviation_reason or "").strip()
    with transaction.atomic():
        pr = PurchaseRequest.objects.select_for_update().get(code=request_code)
        quotes = list(pr.quotations.select_related("supplier"))
        ranked = sorted(quotes, key=lambda q: q.weighted_total, reverse=True)
        chosen = next((q for q in ranked if str(q.id) == str(quotation_id)), None)
        if not chosen:
            raise WorkflowError("Please select a supplier quotation before confirming.")
        top = ranked[0]
        if chosen.weighted_total < top.weighted_total and not deviation_reason:
            raise WorkflowError(
                f"Deviation rule: {chosen.supplier.name} ({chosen.weighted_total}) is ranked below "
                f"{top.supplier.name} ({top.weighted_total}). A written justification is mandatory.")
        if pr.status != "APPROVED":
            raise WorkflowError("Only an approved request can be ordered." if pr.status != "ORDERED" else "This request has already been ordered.")
        if len(quotes) < MIN_QUOTATIONS:
            raise WorkflowError(f"At least {MIN_QUOTATIONS} quotations are required before ordering (this request has {len(quotes)}).")
        for q in ranked:
            q.is_selected = q.id == chosen.id
            q.save(update_fields=["is_selected"])
        pr.selected_supplier = chosen.supplier
        pr.deviation_reason = deviation_reason
        pr.status = "ORDERED"
        pr.save()
        note = f"Selected {chosen.supplier.name} (Score: {chosen.weighted_total}/5.00, Price: ${chosen.quoted_price:,.2f})."
        if deviation_reason:
            note += f" Deviation reason: {deviation_reason}"
        log_event(user, "Awarded supplier quotation", f"{pr.code} ({pr.title})", note)
    return pr, chosen


def add_quotation(user, pr, form_data):
    """Persist a validated quotation; only allowed while the request can still be ordered."""
    if pr.status not in ("APPROVED", "SUBMITTED"):
        raise WorkflowError("Quotations can only be added before the request is ordered.")
    q = Quotation.objects.create(purchase_request=pr, **form_data)
    log_event(user, "Added supplier quotation", f"{pr.code} ({pr.title})", f"{q.supplier.name}: ${q.quoted_price:,.2f}, {q.lead_time_days} days")
    return q


def confirm_delivery(user, request_code, ratings, comment=""):
    """Mark an ordered request delivered, store the supplier rating and complete the request."""
    with transaction.atomic():
        pr = PurchaseRequest.objects.select_for_update().get(code=request_code)
        if pr.status != "ORDERED" or not pr.selected_supplier_id:
            raise WorkflowError("Delivery can only be confirmed for an ordered request.")
        ev = SupplierEvaluation.objects.create(
            purchase_request=pr, supplier=pr.selected_supplier, comment=(comment or "").strip(),
            rated_by=user.get_full_name() or user.username, **ratings)
        pr.status = "COMPLETED"
        pr.delivered_at = timezone.now()
        pr.save()
        log_event(user, "Confirmed delivery and rated supplier", f"{pr.code} ({pr.title})",
                  f"{pr.selected_supplier.name} scored {ev.score_out_of_100}/100.")
    return pr, ev
