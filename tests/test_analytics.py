import csv
import io
from datetime import timedelta
from decimal import Decimal

from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.analytics import build_dashboard, parse_filters
from core.models import AuditLog, PurchaseRequest, Quotation, Supplier


def make_request(code, cost, status, dept="Marketing", cat="IT equipment", hours=None, **kw):
    now = timezone.now()
    submitted = None if status == "DRAFT" else now - timedelta(days=3)
    decided = submitted + timedelta(hours=hours) if hours is not None else None
    return PurchaseRequest.objects.create(
        code=code, title=f"Item {code}", category=cat, department=dept, estimated_cost=Decimal(cost),
        justification="test", status=status, submitted_at=submitted, decided_at=decided, **kw)


class DashboardCalculationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_users")
        PurchaseRequest.objects.all().delete()
        make_request("T1", "1000.00", "APPROVED", hours=24)
        make_request("T2", "2000.00", "COMPLETED", dept="Finance", cat="Office supplies", hours=48)
        make_request("T3", "8000.00", "ORDERED", hours=96)          # above the $5,000 threshold
        make_request("T4", "500.00", "SUBMITTED")                    # pending
        make_request("T5", "700.00", "REJECTED", hours=12)
        make_request("T6", "9999.00", "DRAFT")                       # drafts are never 'requested'

    def test_totals_exclude_drafts(self):
        d = build_dashboard(parse_filters({}))
        self.assertEqual(d["total_requests"], 5)
        self.assertEqual(d["requested_spend"], Decimal("12200.00"))

    def test_approved_spend_counts_approved_ordered_completed(self):
        d = build_dashboard(parse_filters({}))
        self.assertEqual(d["approved_spend"], Decimal("11000.00"))
        self.assertEqual(d["approved_requests"], 3)

    def test_pending_workload(self):
        d = build_dashboard(parse_filters({}))
        self.assertEqual(d["pending_count"], 1)
        self.assertEqual(d["pending_value"], Decimal("500.00"))

    def test_turnaround_split_at_finance_threshold(self):
        d = build_dashboard(parse_filters({}))
        # <= $5,000: (24 + 48 + 12) / 3 h = 28 h = 1.2 days; > $5,000: 96 h = 4.0 days
        self.assertEqual(d["avg_turnaround_under_days"], 1.2)
        self.assertEqual(d["avg_turnaround_over_days"], 4.0)

    def test_spend_by_department_and_shares(self):
        d = build_dashboard(parse_filters({}))
        rows = {r["name"]: r for r in d["spend_by_department"]}
        self.assertEqual(rows["Marketing"]["total"], Decimal("9000.00"))
        self.assertEqual(rows["Finance"]["total"], Decimal("2000.00"))
        self.assertEqual(sum(r["pct"] for r in d["spend_by_department"]), 100)

    def test_department_and_category_filters(self):
        d = build_dashboard(parse_filters({"department": "Finance"}))
        self.assertEqual(d["approved_spend"], Decimal("2000.00"))
        d = build_dashboard(parse_filters({"category": "IT equipment"}))
        self.assertEqual(d["approved_spend"], Decimal("9000.00"))

    def test_invalid_filter_values_are_ignored(self):
        f = parse_filters({"date_from": "not-a-date", "supplier": "abc"})
        self.assertIsNone(f["date_from"])
        self.assertEqual(build_dashboard(f)["total_requests"], 5)

    def test_date_filter_excludes_old_requests(self):
        old = PurchaseRequest.objects.get(code="T1")
        PurchaseRequest.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=60))
        cutoff = (timezone.now() - timedelta(days=30)).date().isoformat()
        d = build_dashboard(parse_filters({"date_from": cutoff}))
        self.assertEqual(d["total_requests"], 4)


class DashboardAccessAndExportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_users")
        make_request("X1", "100.00", "APPROVED", hours=5, requester_name="=cmd|' /C calc'!A0")

    def test_requester_blocked(self):
        self.client.login(username="requester_test", password="Pass1234!")
        self.assertEqual(self.client.get(reverse("analytics_dashboard")).status_code, 403)
        self.assertEqual(self.client.get(reverse("export_requests")).status_code, 403)

    def test_anonymous_redirected_to_login(self):
        resp = self.client.get(reverse("analytics_dashboard"))
        self.assertEqual(resp.status_code, 302)

    def test_finance_can_open_dashboard_with_filters(self):
        self.client.login(username="finance_test", password="Pass1234!")
        resp = self.client.get(reverse("analytics_dashboard"), {"department": "Marketing"})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Approved spend by department")

    def test_request_csv_neutralises_formula_injection_and_is_logged(self):
        self.client.login(username="finance_test", password="Pass1234!")
        resp = self.client.get(reverse("export_requests"))
        self.assertEqual(resp["Content-Type"].split(";")[0], "text/csv")
        rows = list(csv.reader(io.StringIO(resp.content.decode())))
        self.assertEqual(rows[0][0], "Code")
        self.assertTrue(any(r[4].startswith("'=") for r in rows[1:]))
        self.assertTrue(AuditLog.objects.filter(action="Exported request register").exists())

    def test_supplier_summary_csv(self):
        self.client.login(username="procurement_test", password="Pass1234!")
        resp = self.client.get(reverse("export_suppliers"))
        self.assertEqual(resp.status_code, 200)
        header = resp.content.decode().splitlines()[0]
        self.assertIn("Average weighted score", header)


class SchemaRuleTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.sup = Supplier.objects.create(name="Rule Supplier", category="IT equipment")
        cls.pr = make_request("R1", "100.00", "SUBMITTED")

    def test_one_quotation_per_supplier_per_request(self):
        Quotation.objects.create(purchase_request=self.pr, supplier=self.sup, quoted_price=Decimal("90.00"))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Quotation.objects.create(purchase_request=self.pr, supplier=self.sup, quoted_price=Decimal("95.00"))

    def test_scores_must_be_between_1_and_5(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Quotation.objects.create(purchase_request=self.pr, supplier=self.sup, quoted_price=Decimal("90.00"), quality_score=9)

    def test_cost_must_be_positive(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            make_request("R2", "0.00", "SUBMITTED")


class SeedDemoDataTests(TestCase):
    def test_seed_creates_requested_volume_and_is_repeatable(self):
        call_command("seed_demo_data", "--requests", "60", "--suppliers", "12", "--seed", "7", verbosity=0)
        self.assertEqual(PurchaseRequest.objects.filter(code__startswith="PR-D").count(), 60)
        self.assertEqual(Supplier.objects.filter(name__startswith="Demo Supplier").count(), 12)
        total = PurchaseRequest.objects.filter(code__startswith="PR-D").count()
        call_command("seed_demo_data", "--requests", "60", "--suppliers", "12", "--seed", "7", "--reset", verbosity=0)
        self.assertEqual(PurchaseRequest.objects.filter(code__startswith="PR-D").count(), total)
