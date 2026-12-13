from decimal import Decimal
from django.conf import settings
from django.db import models


class Supplier(models.Model):
    STATUS_CHOICES = [
        ("ACTIVE", "Active"),
        ("PROBATION", "Probation"),
        ("INACTIVE", "Inactive"),
    ]
    name = models.CharField(max_length=120)
    abn = models.CharField(max_length=32, blank=True)
    category = models.CharField(max_length=80)
    contact_email = models.EmailField(blank=True)
    default_lead_time_days = models.PositiveIntegerField(default=5)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="ACTIVE")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def evaluation_average(self):
        """Average post-delivery score out of 100 (None until a delivery has been rated)."""
        scores = [e.score_out_of_100 for e in self.evaluations.all()]
        return round(sum(scores) / len(scores), 1) if scores else None

    @property
    def average_score(self):
        quotes = list(self.quotations.all())
        if not quotes:
            return None
        avg = sum(q.weighted_total for q in quotes) / len(quotes)
        return round(avg, 2)


class PurchaseRequest(models.Model):
    STATUS_CHOICES = [
        ("DRAFT", "Draft"),
        ("SUBMITTED", "Submitted"),
        ("RETURNED", "Returned"),
        ("APPROVED", "Approved"),
        ("REJECTED", "Rejected"),
        ("ORDERED", "Ordered"),
        ("COMPLETED", "Completed"),
    ]
    FLAG_CHOICES = [
        ("OVERDUE", "Overdue"),
        ("DUE_SOON", "Due soon"),
        ("ON_TRACK", "On track"),
    ]

    code = models.CharField(max_length=20, unique=True)
    title = models.CharField(max_length=160)
    category = models.CharField(max_length=80, default="IT equipment")
    department = models.CharField(max_length=80, default="Marketing")
    quantity = models.PositiveIntegerField(default=1)
    estimated_cost = models.DecimalField(max_digits=10, decimal_places=2)
    required_by = models.DateField(null=True, blank=True)
    justification = models.TextField()
    attachment_names = models.CharField(max_length=255, blank=True, default="quote_supplierA.pdf, specs.pdf")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="SUBMITTED")
    sla_flag = models.CharField(max_length=20, choices=FLAG_CHOICES, default="ON_TRACK")
    requester_name = models.CharField(max_length=100, default="Sam Lee")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    manager_comment = models.TextField(blank=True)
    selected_supplier = models.ForeignKey(Supplier, on_delete=models.SET_NULL, null=True, blank=True)
    deviation_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    submission_round = models.PositiveSmallIntegerField(default=1)  # +1 each time a returned request is resubmitted
    delivered_at = models.DateTimeField(null=True, blank=True)       # set when Procurement confirms delivery
    submitted_at = models.DateTimeField(null=True, blank=True)  # set when the request is submitted
    decided_at = models.DateTimeField(null=True, blank=True)    # set when approved / returned / rejected

    class Meta:
        ordering = ["-id"]
        indexes = [
            models.Index(fields=["status"], name="pr_status_idx"),
            models.Index(fields=["department", "status"], name="pr_dept_status_idx"),
            models.Index(fields=["category"], name="pr_category_idx"),
            models.Index(fields=["created_at"], name="pr_created_idx"),
        ]
        constraints = [
            models.CheckConstraint(condition=models.Q(estimated_cost__gt=0), name="pr_cost_positive"),
        ]

    def __str__(self):
        return f"{self.code} - {self.title}"

    @property
    def requires_finance_approval(self):
        return self.estimated_cost > Decimal("5000.00")


class Quotation(models.Model):
    """Weighted Scorecard: Cost 40%, Delivery 30%, Quality 20%, Service 10% (all 1-5 scale)."""
    purchase_request = models.ForeignKey(PurchaseRequest, related_name="quotations", on_delete=models.CASCADE)
    supplier = models.ForeignKey(Supplier, related_name="quotations", on_delete=models.CASCADE)
    quoted_price = models.DecimalField(max_digits=10, decimal_places=2)
    lead_time_days = models.PositiveIntegerField(default=5)
    delivery_score = models.PositiveSmallIntegerField(default=4)  # 1-5
    quality_score = models.PositiveSmallIntegerField(default=4)   # 1-5
    service_score = models.PositiveSmallIntegerField(default=4)   # 1-5
    is_selected = models.BooleanField(default=False)

    class Meta:
        ordering = ["quoted_price"]
        constraints = [
            models.UniqueConstraint(fields=["purchase_request", "supplier"], name="uniq_quote_per_supplier"),
            models.CheckConstraint(
                condition=models.Q(delivery_score__gte=1, delivery_score__lte=5,
                                   quality_score__gte=1, quality_score__lte=5,
                                   service_score__gte=1, service_score__lte=5),
                name="quote_scores_1_to_5",
            ),
        ]

    @property
    def cost_score(self):
        siblings = self.purchase_request.quotations.all()
        prices = [q.quoted_price for q in siblings if q.quoted_price > 0]
        if not prices or self.quoted_price <= 0:
            return 5.0
        lowest = min(prices)
        return round(float(lowest / self.quoted_price) * 5.0, 2)

    @property
    def weighted_total(self):
        total = (
            self.cost_score * 0.40
            + float(self.delivery_score) * 0.30
            + float(self.quality_score) * 0.20
            + float(self.service_score) * 0.10
        )
        return round(total, 2)


class AuditLog(models.Model):
    actor = models.CharField(max_length=100)
    role = models.CharField(max_length=60)
    action = models.CharField(max_length=120)
    target = models.CharField(max_length=120)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["created_at"], name="audit_created_idx")]


class Approval(models.Model):
    """One approval decision at one stage (Line Manager, then Finance above $5,000)."""
    STAGE_CHOICES = [("MANAGER", "Line Manager"), ("FINANCE", "Finance")]
    DECISION_CHOICES = [("APPROVED", "Approved"), ("RETURNED", "Returned"), ("REJECTED", "Rejected")]

    purchase_request = models.ForeignKey(PurchaseRequest, related_name="approvals", on_delete=models.CASCADE)
    stage = models.CharField(max_length=10, choices=STAGE_CHOICES)
    decision = models.CharField(max_length=10, choices=DECISION_CHOICES)
    approver = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    approver_name = models.CharField(max_length=100)  # kept as text so history survives user deletion
    comment = models.TextField(blank=True)
    submission_round = models.PositiveSmallIntegerField(default=1)
    decided_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["decided_at", "id"]
        constraints = [
            # one decision per stage per submission round: stops duplicate approvals
            models.UniqueConstraint(fields=["purchase_request", "stage", "submission_round"], name="uniq_decision_per_stage_round"),
        ]

    def __str__(self):
        return f"{self.purchase_request.code} {self.stage}: {self.decision}"


class SupplierEvaluation(models.Model):
    """Post-delivery rating (1-5 each). Score out of 100 = delivery 30%, quality 30%, price 20%, responsiveness 20%."""
    purchase_request = models.OneToOneField(PurchaseRequest, related_name="evaluation", on_delete=models.CASCADE)
    supplier = models.ForeignKey(Supplier, related_name="evaluations", on_delete=models.CASCADE)
    delivery_rating = models.PositiveSmallIntegerField()
    quality_rating = models.PositiveSmallIntegerField()
    price_rating = models.PositiveSmallIntegerField()
    responsiveness_rating = models.PositiveSmallIntegerField()
    comment = models.TextField(blank=True)
    rated_by = models.CharField(max_length=100)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(delivery_rating__gte=1, delivery_rating__lte=5,
                                   quality_rating__gte=1, quality_rating__lte=5,
                                   price_rating__gte=1, price_rating__lte=5,
                                   responsiveness_rating__gte=1, responsiveness_rating__lte=5),
                name="evaluation_ratings_1_to_5",
            ),
        ]

    @property
    def score_out_of_100(self):
        total = (self.delivery_rating * 30 + self.quality_rating * 30 + self.price_rating * 20 + self.responsiveness_rating * 20)
        return round(total / 5, 1)
