from decimal import Decimal
from django.test import TestCase
from django.core.management import call_command
from django.contrib.auth import get_user_model
from django.urls import reverse
from core.models import PurchaseRequest

User = get_user_model()


class ProcureFlowUIKitTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_users")

    def test_weighted_scorecard_calculation(self):
        pr = PurchaseRequest.objects.get(code="PR-1042")
        quotes = sorted(pr.quotations.all(), key=lambda q: q.weighted_total, reverse=True)
        self.assertEqual(quotes[0].supplier.name, "Apex Office Tech")
        self.assertAlmostEqual(quotes[0].weighted_total, 4.63, places=2)

    def test_deviation_reason_enforced_for_lower_scored_supplier(self):
        self.client.login(username="procurement_test", password="Pass1234!")
        pr = PurchaseRequest.objects.get(code="PR-1042")
        lowest_score_quote = sorted(pr.quotations.all(), key=lambda q: q.weighted_total)[0]
        resp = self.client.post(
            reverse("quotation_list"),
            {"selected_quote_id": lowest_score_quote.id, "deviation_reason": ""},
            follow=True,
        )
        self.assertContains(resp, "A written justification is mandatory")

    def test_requester_blocked_from_suppliers_403(self):
        self.client.login(username="requester_test", password="Pass1234!")
        resp = self.client.get(reverse("supplier_list"))
        self.assertEqual(resp.status_code, 403)
