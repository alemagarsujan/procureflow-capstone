"""Generate a synthetic dataset for the performance/NFR check (default 500 requests, 50 suppliers).

    python manage.py seed_demo_data                 # 500 requests, 50 suppliers
    python manage.py seed_demo_data --reset         # remove earlier demo rows first
    python manage.py seed_demo_data --benchmark     # also time the dashboard queries

Only invented data is created. Demo rows are recognisable (codes PR-D0001..., suppliers "Demo Supplier NN")
so they can be removed with --reset without touching the hand-made seed data from seed_users.
"""
import random
import statistics
import time
from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.utils import timezone

from core.analytics import build_dashboard, parse_filters
from core.models import PurchaseRequest, Quotation, Supplier

CATEGORIES = ["IT equipment", "Office supplies", "Marketing & Events", "Software & SaaS", "Freight & Logistics"]
DEPARTMENTS = ["Marketing", "Finance", "Engineering", "Operations"]
REQUESTERS = ["Sam Lee", "Mia Chen", "Ali Hassan", "Jordan Kim", "Chris Park", "Nina Rossi", "Tom Wright", "Aisha Khan"]
ITEMS = {
    "IT equipment": ["Laptops", "Monitors", "Docking stations", "Network switches", "Headsets"],
    "Office supplies": ["Printer paper", "Toner cartridges", "Office chairs", "Whiteboards", "Stationery pack"],
    "Marketing & Events": ["Trade show booth", "Print collateral", "Event catering", "Promo merchandise"],
    "Software & SaaS": ["Design licences", "Project tool seats", "Security suite", "Analytics subscription"],
    "Freight & Logistics": ["Pallet freight", "Courier account", "Warehouse storage"],
}
COST_RANGE = {"IT equipment": (900, 14000), "Office supplies": (80, 3500), "Marketing & Events": (300, 9000),
              "Software & SaaS": (200, 8000), "Freight & Logistics": (150, 4500)}
STATUS_WEIGHTS = [("SUBMITTED", 12), ("APPROVED", 18), ("ORDERED", 22), ("COMPLETED", 28), ("REJECTED", 8), ("RETURNED", 6), ("DRAFT", 6)]


class Command(BaseCommand):
    help = "Create a synthetic dataset (default 500 requests, 50 suppliers) and optionally benchmark the dashboard."

    def add_arguments(self, parser):
        parser.add_argument("--requests", type=int, default=500)
        parser.add_argument("--suppliers", type=int, default=50)
        parser.add_argument("--seed", type=int, default=2026, help="random seed so the dataset is repeatable")
        parser.add_argument("--reset", action="store_true", help="delete earlier demo rows first")
        parser.add_argument("--benchmark", action="store_true", help="time the dashboard queries afterwards")

    def handle(self, *args, **o):
        rng = random.Random(o["seed"])
        if o["reset"]:
            PurchaseRequest.objects.filter(code__startswith="PR-D").delete()
            Supplier.objects.filter(name__startswith="Demo Supplier").delete()

        suppliers = []
        for i in range(1, o["suppliers"] + 1):
            cat = CATEGORIES[(i - 1) % len(CATEGORIES)]
            suppliers.append(Supplier(
                name=f"Demo Supplier {i:02d}", abn=f"{rng.randint(10, 99)} {rng.randint(100, 999)} {rng.randint(100, 999)} {rng.randint(100, 999)}",
                category=cat, contact_email=f"quotes{i:02d}@demo-supplier.example", default_lead_time_days=rng.randint(2, 14),
                status=rng.choices(["ACTIVE", "PROBATION", "INACTIVE"], [80, 14, 6])[0]))
        Supplier.objects.bulk_create(suppliers, ignore_conflicts=True)
        by_cat = {c: list(Supplier.objects.filter(name__startswith="Demo Supplier", category=c, status__in=["ACTIVE", "PROBATION"]))
                  for c in CATEGORIES}

        now = timezone.now()
        statuses, weights = zip(*STATUS_WEIGHTS)
        requests, meta = [], []
        for n in range(1, o["requests"] + 1):
            cat = rng.choice(CATEGORIES)
            lo, hi = COST_RANGE[cat]
            cost = Decimal(rng.randint(lo * 100, hi * 100)) / 100
            status = rng.choices(statuses, weights)[0]
            created = now - timedelta(days=rng.randint(1, 180), hours=rng.randint(0, 23), minutes=rng.randint(0, 59))
            submitted = None if status == "DRAFT" else created + timedelta(minutes=rng.randint(5, 240))
            decided = None
            if status not in ("DRAFT", "SUBMITTED"):
                # a Finance step on requests above $5,000 makes them slower - the insight the dashboard shows
                hours = rng.gauss(96 if cost > 5000 else 29, 14 if cost > 5000 else 8)
                decided = submitted + timedelta(hours=max(2, hours))
            item = rng.choice(ITEMS[cat])
            requests.append(PurchaseRequest(
                code=f"PR-D{n:04d}", title=f"{item} ({rng.randint(1, 20)} units)", category=cat, department=rng.choice(DEPARTMENTS),
                quantity=rng.randint(1, 20), estimated_cost=cost, required_by=(created + timedelta(days=rng.randint(7, 45))).date(),
                justification="Synthetic demo request used for performance testing.", attachment_names="",
                status=status, sla_flag=rng.choice(["ON_TRACK", "ON_TRACK", "DUE_SOON", "OVERDUE"]), requester_name=rng.choice(REQUESTERS),
                submitted_at=submitted, decided_at=decided))
            meta.append((created, cat, status, cost))
        PurchaseRequest.objects.bulk_create(requests)

        # created_at is auto_now_add, so backdate it with a bulk update after the insert
        saved = list(PurchaseRequest.objects.filter(code__startswith="PR-D").order_by("code"))
        created_by_code = {f"PR-D{i:04d}": m for i, m in enumerate(meta, 1)}
        for pr in saved:
            pr.created_at = created_by_code[pr.code][0]
        PurchaseRequest.objects.bulk_update(saved, ["created_at"], batch_size=500)

        quotes = []
        for pr in saved:
            _, cat, status, cost = created_by_code[pr.code]
            if status in ("DRAFT", "SUBMITTED") and rng.random() < 0.5:
                continue
            pool = by_cat.get(cat) or []
            if len(pool) < 2:
                continue
            picks = rng.sample(pool, min(len(pool), rng.choice([2, 3])))
            for sup in picks:
                quotes.append(Quotation(
                    purchase_request=pr, supplier=sup, quoted_price=(cost * Decimal(rng.uniform(0.85, 1.15))).quantize(Decimal("0.01")),
                    lead_time_days=rng.randint(2, 15), delivery_score=rng.randint(2, 5), quality_score=rng.randint(2, 5), service_score=rng.randint(2, 5)))
        Quotation.objects.bulk_create(quotes, ignore_conflicts=True)

        # record the award on ordered / completed requests (highest weighted score wins, as in the scorecard rule)
        for pr in PurchaseRequest.objects.filter(code__startswith="PR-D", status__in=["ORDERED", "COMPLETED"]).prefetch_related("quotations__supplier"):
            qs = list(pr.quotations.all())
            if qs:
                best = max(qs, key=lambda q: q.weighted_total)
                best.is_selected = True
                best.save(update_fields=["is_selected"])
                pr.selected_supplier = best.supplier
                pr.save(update_fields=["selected_supplier"])

        self.stdout.write(self.style.SUCCESS(
            f"Demo data ready: {PurchaseRequest.objects.count()} requests, {Supplier.objects.count()} suppliers, {Quotation.objects.count()} quotations."))
        if o["benchmark"]:
            self.benchmark()

    def benchmark(self):
        runs = []
        for _ in range(7):
            t = time.perf_counter()
            build_dashboard(parse_filters({}))
            runs.append(time.perf_counter() - t)
        filtered = []
        for _ in range(7):
            t = time.perf_counter()
            build_dashboard(parse_filters({"department": "Marketing", "category": "IT equipment"}))
            filtered.append(time.perf_counter() - t)
        self.stdout.write(f"Dashboard build time over {PurchaseRequest.objects.count()} requests: "
                          f"median {statistics.median(runs) * 1000:.0f} ms (unfiltered), "
                          f"{statistics.median(filtered) * 1000:.0f} ms (filtered); worst {max(runs) * 1000:.0f} ms.")
