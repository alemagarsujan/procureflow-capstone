from decimal import Decimal
from django.test import TestCase
from django.core.management import call_command
from django.contrib.auth import get_user_model
from django.urls import reverse
from core.models import AuditLog, PurchaseRequest, Supplier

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
            reverse("quotation_list") + "?pr=PR-1042",
            {"selected_quote_id": lowest_score_quote.id, "deviation_reason": ""},
            follow=True,
        )
        self.assertContains(resp, "A written justification is mandatory")

    def test_requester_blocked_from_suppliers_403(self):
        self.client.login(username="requester_test", password="Pass1234!")
        resp = self.client.get(reverse("supplier_list"))
        self.assertEqual(resp.status_code, 403)


class SupplierManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_users")

    def setUp(self):
        self.client.login(username="procurement_test", password="Pass1234!")
        self.supplier = Supplier.objects.create(name="Test Supplier Pty Ltd", category="IT equipment")

    def test_add_supplier_and_log(self):
        resp = self.client.post(reverse("supplier_create"), {
            "name": "New Vendor", "abn": "51 824 753 556", "category": "IT equipment",
            "contact_email": "a@b.com", "default_lead_time_days": 5, "status": "ACTIVE"})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(Supplier.objects.filter(name="New Vendor").exists())
        self.assertTrue(AuditLog.objects.filter(action="Added supplier", target="New Vendor").exists())

    def test_duplicate_name_rejected(self):
        resp = self.client.post(reverse("supplier_create"), {
            "name": "test supplier pty ltd", "category": "IT equipment",
            "default_lead_time_days": 5, "status": "ACTIVE"})
        self.assertContains(resp, "already exists")

    def test_edit_supplier(self):
        resp = self.client.post(reverse("supplier_edit", args=[self.supplier.pk]), {
            "name": "Test Supplier Pty Ltd", "category": "Office supplies",
            "default_lead_time_days": 9, "status": "ACTIVE"})
        self.assertEqual(resp.status_code, 302)
        self.supplier.refresh_from_db()
        self.assertEqual(self.supplier.default_lead_time_days, 9)
        self.assertTrue(AuditLog.objects.filter(action="Edited supplier").exists())

    def test_change_status_logged(self):
        self.client.post(reverse("supplier_status", args=[self.supplier.pk]), {"status": "INACTIVE"})
        self.supplier.refresh_from_db()
        self.assertEqual(self.supplier.status, "INACTIVE")
        self.assertTrue(AuditLog.objects.filter(action="Changed supplier status").exists())

    def test_invalid_status_ignored(self):
        self.client.post(reverse("supplier_status", args=[self.supplier.pk]), {"status": "HACKED"})
        self.supplier.refresh_from_db()
        self.assertEqual(self.supplier.status, "ACTIVE")

    def test_requester_blocked_from_edit_and_status(self):
        self.client.logout()
        self.client.login(username="requester_test", password="Pass1234!")
        self.assertEqual(self.client.get(reverse("supplier_edit", args=[self.supplier.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("supplier_status", args=[self.supplier.pk]), {"status": "INACTIVE"}).status_code, 403)
