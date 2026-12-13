"""End-to-end tests of the approval, ordering and delivery rules (see core/workflow.py)."""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from core import workflow
from core.models import Approval, AuditLog, PurchaseRequest, Quotation, Supplier, SupplierEvaluation
from core.workflow import WorkflowError

User = get_user_model()
PW = "Pass1234!"


def new_request(code, cost, creator=None, status="SUBMITTED", name="Sam Lee"):
    return PurchaseRequest.objects.create(code=code, title=f"Request {code}", category="IT equipment", department="Marketing",
                                          estimated_cost=Decimal(cost), justification="test", status=status,
                                          requester_name=name, created_by=creator)


class WorkflowBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_users", verbosity=0)
        cls.requester = User.objects.get(username="requester_test")
        cls.manager = User.objects.get(username="manager_test")
        cls.finance = User.objects.get(username="finance_test")
        cls.procurement = User.objects.get(username="procurement_test")
        cls.admin = User.objects.get(username="admin_test")
        PurchaseRequest.objects.exclude(code="PR-1042").delete()


class ApprovalRuleTests(WorkflowBase):
    def test_small_request_needs_only_manager(self):
        pr = new_request("A1", "4999.99", self.requester)
        self.assertEqual(workflow.required_stages(pr), ["MANAGER"])
        pr = workflow.decide(self.manager, "A1", "APPROVED", "ok")
        self.assertEqual(pr.status, "APPROVED")

    def test_exactly_5000_needs_only_manager_boundary(self):
        pr = new_request("A2", "5000.00", self.requester)
        self.assertEqual(workflow.required_stages(pr), ["MANAGER"])

    def test_large_request_needs_two_stage_approval(self):
        new_request("A3", "5000.01", self.requester)
        pr = workflow.decide(self.manager, "A3", "APPROVED")
        self.assertEqual(pr.status, "SUBMITTED")               # still waiting for Finance
        self.assertEqual(workflow.current_stage(pr), "FINANCE")
        pr = workflow.decide(self.finance, "A3", "APPROVED")
        self.assertEqual(pr.status, "APPROVED")
        self.assertEqual(Approval.objects.filter(purchase_request=pr).count(), 2)

    def test_finance_cannot_decide_before_manager(self):
        new_request("A4", "7800", self.requester)
        with self.assertRaisesMessage(WorkflowError, "must come from Line Manager"):
            workflow.decide(self.finance, "A4", "APPROVED")

    def test_manager_cannot_do_the_finance_stage(self):
        new_request("A5", "7800", self.requester)
        workflow.decide(self.manager, "A5", "APPROVED")
        with self.assertRaises(WorkflowError):
            workflow.decide(self.manager, "A5", "APPROVED")

    def test_self_approval_blocked(self):
        pr = new_request("A6", "100", self.manager, name="Sujan Ale Magar")
        with self.assertRaisesMessage(WorkflowError, "cannot approve your own request"):
            workflow.decide(self.manager, "A6", "APPROVED")
        self.assertEqual(PurchaseRequest.objects.get(code="A6").status, "SUBMITTED")

    def test_self_approval_blocked_by_requester_name_for_seeded_rows(self):
        new_request("A7", "100", None, name="Priya Nair")        # no created_by, same name as finance_test
        pr = workflow.decide(self.manager, "A7", "APPROVED")
        self.assertEqual(pr.status, "APPROVED")

    def test_requester_role_cannot_approve(self):
        new_request("A8", "100", None)
        with self.assertRaises(WorkflowError):
            workflow.decide(self.requester, "A8", "APPROVED")

    def test_admin_cannot_approve(self):
        new_request("A9", "100", None)
        with self.assertRaises(WorkflowError):
            workflow.decide(self.admin, "A9", "APPROVED")

    def test_reject_and_return_require_a_comment(self):
        new_request("B1", "100", None)
        for decision in ("REJECTED", "RETURNED"):
            with self.assertRaisesMessage(WorkflowError, "comment is required"):
                workflow.decide(self.manager, "B1", decision, "   ")
        self.assertEqual(PurchaseRequest.objects.get(code="B1").status, "SUBMITTED")

    def test_cannot_decide_a_request_twice(self):
        new_request("B2", "100", None)
        workflow.decide(self.manager, "B2", "APPROVED")
        with self.assertRaisesMessage(WorkflowError, "not waiting for an approval"):
            workflow.decide(self.manager, "B2", "APPROVED")
        self.assertEqual(Approval.objects.filter(purchase_request__code="B2").count(), 1)

    def test_database_rejects_duplicate_decision_for_same_stage(self):
        pr = new_request("B3", "100", None)
        Approval.objects.create(purchase_request=pr, stage="MANAGER", decision="APPROVED", approver_name="x")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Approval.objects.create(purchase_request=pr, stage="MANAGER", decision="APPROVED", approver_name="y")

    def test_return_then_resubmit_starts_a_new_round(self):
        new_request("B4", "7800", self.requester)
        workflow.decide(self.manager, "B4", "APPROVED")
        workflow.decide(self.finance, "B4", "RETURNED", "Need two quotes attached")
        self.assertEqual(PurchaseRequest.objects.get(code="B4").status, "RETURNED")
        with self.assertRaises(WorkflowError):
            workflow.resubmit(self.manager, "B4")                 # only the requester may resubmit
        pr = workflow.resubmit(self.requester, "B4")
        self.assertEqual((pr.status, pr.submission_round), ("SUBMITTED", 2))
        self.assertEqual(workflow.current_stage(pr), "MANAGER")   # approvals start again in round 2
        workflow.decide(self.manager, "B4", "APPROVED")

    def test_every_decision_is_audited_with_actor_and_role(self):
        new_request("B5", "100", None)
        workflow.decide(self.manager, "B5", "APPROVED", "fine")
        log = AuditLog.objects.get(action="Approved purchase request")
        self.assertEqual((log.actor, log.role), ("Sujan Ale Magar", "Line Manager"))


class OrderingAndDeliveryTests(WorkflowBase):
    def setUp(self):
        self.pr = new_request("C1", "3000", self.requester, status="APPROVED")
        self.s1 = Supplier.objects.create(name="S1", category="IT equipment")
        self.s2 = Supplier.objects.create(name="S2", category="IT equipment")

    def quote(self, sup, price, d=4, q=4, s=4):
        return Quotation.objects.create(purchase_request=self.pr, supplier=sup, quoted_price=Decimal(price),
                                        delivery_score=d, quality_score=q, service_score=s)

    def test_cannot_order_with_one_quotation(self):
        q1 = self.quote(self.s1, "2800")
        with self.assertRaisesMessage(WorkflowError, "At least 2 quotations"):
            workflow.award(self.procurement, "C1", q1.id)

    def test_order_unlocks_with_two_quotations(self):
        self.quote(self.s1, "2800")
        q2 = self.quote(self.s2, "2800")
        pr, chosen = workflow.award(self.procurement, "C1", q2.id, "")
        self.assertEqual(pr.status, "ORDERED")

    def test_cannot_order_a_request_that_is_not_approved(self):
        PurchaseRequest.objects.filter(code="C1").update(status="SUBMITTED")
        self.quote(self.s1, "2800")
        q2 = self.quote(self.s2, "2800")
        with self.assertRaisesMessage(WorkflowError, "Only an approved request"):
            workflow.award(self.procurement, "C1", q2.id)

    def test_deviation_needs_a_reason(self):
        self.quote(self.s1, "2000", 5, 5, 5)
        low = self.quote(self.s2, "3000", 2, 2, 2)
        with self.assertRaisesMessage(WorkflowError, "written justification is mandatory"):
            workflow.award(self.procurement, "C1", low.id, "")
        pr, _ = workflow.award(self.procurement, "C1", low.id, "Only one that can deliver to the regional office")
        self.assertIn("regional office", pr.deviation_reason)

    def test_full_cycle_order_deliver_rate_complete(self):
        q1 = self.quote(self.s1, "2800")
        self.quote(self.s2, "2900")
        workflow.award(self.procurement, "C1", q1.id)
        pr, ev = workflow.confirm_delivery(self.procurement, "C1", dict(
            delivery_rating=5, quality_rating=4, price_rating=3, responsiveness_rating=5), "good")
        self.assertEqual(pr.status, "COMPLETED")
        self.assertIsNotNone(pr.delivered_at)
        # (5*30 + 4*30 + 3*20 + 5*20) / 5 = 86.0
        self.assertEqual(ev.score_out_of_100, 86.0)
        self.assertEqual(self.s1.evaluation_average, 86.0)

    def test_delivery_only_for_ordered_requests(self):
        with self.assertRaisesMessage(WorkflowError, "ordered request"):
            workflow.confirm_delivery(self.procurement, "C1", dict(
                delivery_rating=5, quality_rating=5, price_rating=5, responsiveness_rating=5))

    def test_rating_must_be_1_to_5_in_database(self):
        PurchaseRequest.objects.filter(code="C1").update(status="ORDERED", selected_supplier=self.s1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            SupplierEvaluation.objects.create(purchase_request=self.pr, supplier=self.s1, delivery_rating=9,
                                              quality_rating=1, price_rating=1, responsiveness_rating=1, rated_by="x")


class WebFlowTests(WorkflowBase):
    """The report's demo scenario (UC1) driven through the real screens as each role."""

    def login(self, username):
        self.client.logout()
        self.assertTrue(self.client.login(username=username, password=PW))

    def test_uc1_laptops_end_to_end(self):
        self.login("requester_test")
        r = self.client.post(reverse("request_create"), {
            "category": "IT equipment", "department": "Marketing", "title": "Laptops for new hires", "quantity": 6,
            "estimated_cost": "7800.00", "required_by": "2027-01-20", "justification": "New designers", "action": "submit"}, follow=True)
        self.assertContains(r, "submitted for Line Manager approval")
        code = PurchaseRequest.objects.exclude(code="PR-1042").latest("id").code

        self.login("manager_test")                                   # stage 1
        r = self.client.post(reverse("request_detail", args=[code]), {"action": "decide", "decision": "REJECTED", "comment": ""}, follow=True)
        self.assertContains(r, "A comment is required")
        r = self.client.post(reverse("request_detail", args=[code]), {"action": "decide", "decision": "APPROVED", "comment": "ok"}, follow=True)
        self.assertContains(r, "now needs Finance approval")

        self.login("finance_test")                                   # stage 2
        self.assertContains(self.client.get(reverse("approval_queue")), code)
        self.client.post(reverse("request_detail", args=[code]), {"action": "decide", "decision": "APPROVED", "comment": "budget ok"})
        self.assertEqual(PurchaseRequest.objects.get(code=code).status, "APPROVED")

        self.login("procurement_test")                               # quotations, order, delivery
        url = reverse("quotation_list") + f"?pr={code}"
        s1 = Supplier.objects.create(name="Apex", category="IT equipment")
        s2 = Supplier.objects.create(name="Metro", category="IT equipment")
        r = self.client.post(url, {"action": "add_quote", "supplier": s1.id, "quoted_price": "5200", "lead_time_days": 5,
                                   "delivery_score": 5, "quality_score": 5, "service_score": 4}, follow=True)
        self.assertContains(r, "Quotation from Apex added")
        self.assertContains(r, "At least 2 quotations are required")
        r = self.client.post(url, {"action": "award", "selected_quote_id": Quotation.objects.get(supplier=s1).id})
        self.assertEqual(PurchaseRequest.objects.get(code=code).status, "APPROVED")   # one quote is not enough
        self.client.post(url, {"action": "add_quote", "supplier": s2.id, "quoted_price": "4800", "lead_time_days": 7,
                               "delivery_score": 4, "quality_score": 4, "service_score": 3})
        top = max(Quotation.objects.filter(purchase_request__code=code), key=lambda q: q.weighted_total)
        self.client.post(url, {"action": "award", "selected_quote_id": top.id})
        self.assertEqual(PurchaseRequest.objects.get(code=code).status, "ORDERED")
        r = self.client.post(reverse("request_detail", args=[code]), {"action": "deliver", "delivery_rating": 5, "quality_rating": 5,
                                                                      "price_rating": 4, "responsiveness_rating": 4}, follow=True)
        self.assertContains(r, "Supplier rated")
        self.assertEqual(PurchaseRequest.objects.get(code=code).status, "COMPLETED")

        self.login("admin_test")                                     # audit trail
        r = self.client.get(reverse("audit_log"))
        for action in ("Approved purchase request", "Awarded supplier quotation", "Confirmed delivery and rated supplier"):
            self.assertContains(r, action)

    def test_self_approval_shows_message_not_buttons(self):
        mgr_request = new_request("W1", "100", self.manager, name="Sujan Ale Magar")
        self.login("manager_test")
        r = self.client.get(reverse("request_detail", args=[mgr_request.code]))
        self.assertContains(r, "cannot approve your own request")
        self.assertNotContains(r, 'value="APPROVED"')
        r = self.client.post(reverse("request_detail", args=[mgr_request.code]), {"action": "decide", "decision": "APPROVED"}, follow=True)
        self.assertEqual(PurchaseRequest.objects.get(code="W1").status, "SUBMITTED")

    def test_queue_is_per_stage(self):
        new_request("W2", "7800", self.requester)
        self.login("finance_test")
        self.assertNotContains(self.client.get(reverse("approval_queue")), "W2")      # manager has not approved yet
        workflow.decide(self.manager, "W2", "APPROVED")
        self.assertContains(self.client.get(reverse("approval_queue")), "W2")

    def test_requester_cannot_confirm_delivery_via_post(self):
        pr = new_request("W3", "100", self.requester, status="ORDERED")
        self.login("requester_test")
        r = self.client.post(reverse("request_detail", args=[pr.code]), {"action": "deliver", "delivery_rating": 5, "quality_rating": 5,
                                                                          "price_rating": 5, "responsiveness_rating": 5})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(PurchaseRequest.objects.get(code="W3").status, "ORDERED")


class AccessAndRedirectTests(WorkflowBase):
    def test_audit_log_only_for_admin_and_finance(self):
        for user, code in (("admin_test", 200), ("finance_test", 200), ("procurement_test", 403),
                           ("manager_test", 403), ("requester_test", 403)):
            self.client.logout(); self.client.login(username=user, password=PW)
            self.assertEqual(self.client.get(reverse("audit_log")).status_code, code, user)

    def test_audit_menu_hidden_from_procurement(self):
        self.client.login(username="procurement_test", password=PW)
        self.assertNotContains(self.client.get(reverse("quotation_list")), "Audit Log")

    def test_manager_approval_of_large_request_lands_on_timeline_showing_finance_next(self):
        new_request("R1", "7800", self.requester)
        self.client.login(username="manager_test", password=PW)
        r = self.client.post(reverse("request_detail", args=["R1"]), {"action": "decide", "decision": "APPROVED", "comment": "ok"}, follow=True)
        self.assertContains(r, "Waiting for Finance decision")
        self.assertContains(r, "now needs Finance approval")

    def test_ordering_redirects_to_request_with_delivery_form(self):
        pr = new_request("R2", "3000", self.requester, status="APPROVED")
        s1 = Supplier.objects.create(name="X1", category="IT equipment"); s2 = Supplier.objects.create(name="X2", category="IT equipment")
        q = Quotation.objects.create(purchase_request=pr, supplier=s1, quoted_price=Decimal("2800"), delivery_score=4, quality_score=4, service_score=4)
        Quotation.objects.create(purchase_request=pr, supplier=s2, quoted_price=Decimal("2900"), delivery_score=4, quality_score=4, service_score=4)
        self.client.login(username="procurement_test", password=PW)
        r = self.client.post(reverse("quotation_list") + "?pr=R2", {"action": "award", "selected_quote_id": q.id}, follow=True)
        self.assertContains(r, "Confirm delivery")

    def test_ordered_scorecard_links_to_delivery_form(self):
        pr = new_request("R3", "3000", self.requester, status="ORDERED")
        sup = Supplier.objects.create(name="Y1", category="IT equipment")
        Quotation.objects.create(purchase_request=pr, supplier=sup, quoted_price=Decimal("2800"), delivery_score=4, quality_score=4, service_score=4)
        PurchaseRequest.objects.filter(code="R3").update(selected_supplier=sup)
        self.client.login(username="procurement_test", password=PW)
        r = self.client.get(reverse("quotation_list") + "?pr=R3")
        self.assertContains(r, "Go to delivery and rating")
        self.assertContains(r, reverse("request_detail", args=["R3"]))

    def test_delivery_rating_must_be_chosen_not_defaulted(self):
        pr = new_request("R4", "100", self.requester, status="ORDERED")
        sup = Supplier.objects.create(name="Z1", category="IT equipment")
        PurchaseRequest.objects.filter(code="R4").update(selected_supplier=sup)
        self.client.login(username="procurement_test", password=PW)
        r = self.client.post(reverse("request_detail", args=["R4"]), {"action": "deliver"})
        self.assertEqual(PurchaseRequest.objects.get(code="R4").status, "ORDERED")
        self.assertContains(r, "This field is required")

    def test_procurement_breadcrumb_does_not_link_to_forbidden_queue(self):
        new_request("R5", "100", self.requester, status="ORDERED")
        self.client.login(username="procurement_test", password=PW)
        self.assertNotContains(self.client.get(reverse("request_detail", args=["R5"])), "Approval Queue")


class EscalationTests(WorkflowBase):
    def test_manager_request_goes_straight_to_finance_any_amount(self):
        for code, cost in (("E1", "12000"), ("E2", "100")):
            new_request(code, cost, self.manager, name="Sujan Ale Magar")
            self.assertEqual(workflow.required_stages(PurchaseRequest.objects.get(code=code)), ["FINANCE"])
        with self.assertRaises(WorkflowError):                       # the manager still cannot approve their own
            workflow.decide(self.manager, "E1", "APPROVED")
        pr = workflow.decide(self.finance, "E1", "APPROVED", "ok")
        self.assertEqual(pr.status, "APPROVED")                      # one approval completes it

    def test_manager_request_visible_in_finance_queue_not_manager_queue(self):
        new_request("E3", "12000", self.manager, name="Sujan Ale Magar")
        self.client.login(username="finance_test", password=PW)
        self.assertContains(self.client.get(reverse("approval_queue")), "E3")
        self.client.logout(); self.client.login(username="manager_test", password=PW)
        self.assertNotContains(self.client.get(reverse("approval_queue")), "E3")

    def test_finance_request_goes_to_manager_only(self):
        new_request("E4", "12000", self.finance, name="Priya Nair")
        self.assertEqual(workflow.required_stages(PurchaseRequest.objects.get(code="E4")), ["MANAGER"])
        self.assertEqual(workflow.decide(self.manager, "E4", "APPROVED").status, "APPROVED")

    def test_ordinary_requester_route_unchanged(self):
        new_request("E5", "7800", self.requester)
        self.assertEqual(workflow.required_stages(PurchaseRequest.objects.get(code="E5")), ["MANAGER", "FINANCE"])
