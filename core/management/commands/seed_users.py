from datetime import date, timedelta
from decimal import Decimal
from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from core.models import AuditLog, PurchaseRequest, Quotation, Supplier

User = get_user_model()

SEED_ACCOUNTS = [
    ("requester_test", "Sam", "Lee", "Requester", "sam.lee@company.com.au", "Pass1234!"),
    ("manager_test", "Sujan", "Ale Magar", "Line Manager", "sujan.alemagar@company.com.au", "Pass1234!"),
    ("procurement_test", "Alex", "Taylor", "Procurement", "alex.taylor@company.com.au", "Pass1234!"),
    ("finance_test", "Priya", "Nair", "Finance / Exec", "priya.finance@company.com.au", "Pass1234!"),
    ("admin_test", "System", "Admin", "Admin", "admin@company.com.au", "Pass1234!"),
]


class Command(BaseCommand):
    help = "Seed all 5 ProcureFlow roles, sample requests, suppliers, and weighted scorecard quotations."

    def handle(self, *args, **options):
        for username, first, last, role_name, email, password in SEED_ACCOUNTS:
            group, _ = Group.objects.get_or_create(name=role_name)
            user, created = User.objects.get_or_create(
                username=username,
                defaults={
                    "first_name": first,
                    "last_name": last,
                    "email": email,
                    "is_staff": (role_name == "Admin"),
                },
            )
            user.first_name = first
            user.last_name = last
            user.email = email
            user.set_password(password)
            user.save()
            user.groups.clear()
            user.groups.add(group)
            self.stdout.write(self.style.SUCCESS(f"{'Created' if created else 'Updated'} {username} -> {role_name}"))

        # Seed Suppliers (matching Week 3-5 examples)
        sup_b, _ = Supplier.objects.get_or_create(
            name="Apex Office Tech",
            defaults={
                "abn": "51 824 753 556",
                "category": "IT equipment",
                "contact_email": "enterprise@apexofficetech.com.au",
                "default_lead_time_days": 5,
                "status": "ACTIVE",
            },
        )
        sup_a, _ = Supplier.objects.get_or_create(
            name="Metro Business Systems",
            defaults={
                "abn": "33 091 442 118",
                "category": "IT equipment",
                "contact_email": "quotes@metrobusiness.com.au",
                "default_lead_time_days": 7,
                "status": "ACTIVE",
            },
        )
        sup_c, _ = Supplier.objects.get_or_create(
            name="Budget Direct IT",
            defaults={
                "abn": "84 612 904 301",
                "category": "IT equipment",
                "contact_email": "sales@budgetdirectit.com.au",
                "default_lead_time_days": 12,
                "status": "PROBATION",
            },
        )
        Supplier.objects.get_or_create(
            name="Pacific Freight & Logistics",
            defaults={
                "abn": "71 402 881 904",
                "category": "Freight & Logistics",
                "contact_email": "ops@pacificfreight.com.au",
                "default_lead_time_days": 4,
                "status": "INACTIVE",
            },
        )

        # Seed Requests matching the Figma screens (PR-1042, PR-1039, PR-1035, PR-1031, PR-1027, PR-1024)
        sample_requests = [
            {
                "code": "PR-1042",
                "title": "Laptops for new hires",
                "category": "IT equipment",
                "department": "Marketing",
                "quantity": 6,
                "estimated_cost": Decimal("7800.00"),
                "required_by": date.today() + timedelta(days=13),
                "justification": "Three new designers start in December and need laptops capable of running design software.",
                "attachment_names": "quote_supplierA.pdf, laptop_specs.pdf",
                "status": "SUBMITTED",
                "sla_flag": "OVERDUE",
                "requester_name": "Sam Lee",
            },
            {
                "code": "PR-1039",
                "title": "Printer toner (x10)",
                "category": "Office supplies",
                "department": "Marketing",
                "quantity": 10,
                "estimated_cost": Decimal("840.00"),
                "required_by": date.today() + timedelta(days=6),
                "justification": "Replacement toner cartridges for Level 3 marketing print station.",
                "attachment_names": "toner_quote.pdf",
                "status": "APPROVED",
                "sla_flag": "ON_TRACK",
                "requester_name": "Priya Nair",
            },
            {
                "code": "PR-1035",
                "title": "Trade show booth",
                "category": "Marketing & Events",
                "department": "Marketing",
                "quantity": 1,
                "estimated_cost": Decimal("4200.00"),
                "required_by": date.today() + timedelta(days=21),
                "justification": "Modular exhibition display stand for Sydney Tech Expo.",
                "attachment_names": "expo_stand_quote.pdf",
                "status": "RETURNED",
                "sla_flag": "DUE_SOON",
                "requester_name": "Jordan Kim",
            },
            {
                "code": "PR-1031",
                "title": "Office chairs (x8)",
                "category": "Office supplies",
                "department": "Operations",
                "quantity": 8,
                "estimated_cost": Decimal("2150.00"),
                "required_by": date.today() + timedelta(days=18),
                "justification": "Ergonomic task chairs for Operations support desk.",
                "attachment_names": "ergo_chairs.pdf",
                "status": "ORDERED",
                "sla_flag": "ON_TRACK",
                "requester_name": "Mia Chen",
            },
            {
                "code": "PR-1027",
                "title": "Design software licence",
                "category": "Software & SaaS",
                "department": "Marketing",
                "quantity": 5,
                "estimated_cost": Decimal("1190.00"),
                "required_by": date.today() + timedelta(days=25),
                "justification": "Annual Figma Organization seats for product design squad.",
                "attachment_names": "figma_invoice.pdf",
                "status": "COMPLETED",
                "sla_flag": "ON_TRACK",
                "requester_name": "Ali Hassan",
            },
            {
                "code": "PR-1024",
                "title": "Catering for workshop",
                "category": "Marketing & Events",
                "department": "Marketing",
                "quantity": 1,
                "estimated_cost": Decimal("380.00"),
                "required_by": None,
                "justification": "Working lunch for quarterly sprint planning workshop.",
                "attachment_names": "",
                "status": "DRAFT",
                "sla_flag": "ON_TRACK",
                "requester_name": "Chris Park",
            },
        ]

        for item in sample_requests:
            PurchaseRequest.objects.get_or_create(code=item["code"], defaults=item)

        # Seed Quotations on PR-1042 matching Sujan's Week 3 Worked Example (4.63 vs 4.18 vs 3.90)
        pr1042 = PurchaseRequest.objects.get(code="PR-1042")
        if not pr1042.quotations.exists():
            Quotation.objects.create(
                purchase_request=pr1042,
                supplier=sup_b,  # Apex Office Tech -> $5,200, Delivery 5, Quality 5, Service 4 -> Total 4.63
                quoted_price=Decimal("5200.00"),
                lead_time_days=5,
                delivery_score=5,
                quality_score=5,
                service_score=4,
            )
            Quotation.objects.create(
                purchase_request=pr1042,
                supplier=sup_a,  # Metro Business Systems -> $4,800, Delivery 4, Quality 4, Service 3 -> Total 4.18
                quoted_price=Decimal("4800.00"),
                lead_time_days=7,
                delivery_score=4,
                quality_score=4,
                service_score=3,
            )
            Quotation.objects.create(
                purchase_request=pr1042,
                supplier=sup_c,  # Budget Direct IT -> $4,500, Delivery 3, Quality 3, Service 4 -> Total 3.90
                quoted_price=Decimal("4500.00"),
                lead_time_days=12,
                delivery_score=3,
                quality_score=3,
                service_score=4,
            )

        if not AuditLog.objects.exists():
            AuditLog.objects.create(
                actor="Sam Lee",
                role="Requester",
                action="Submitted purchase request",
                target="PR-1042 (Laptops for new hires)",
                notes="Request created with 2 quotes attached ($7,800.00 AUD — requires Line Manager + Finance approval).",
            )
