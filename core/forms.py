from django import forms
from .models import PurchaseRequest, Quotation, Supplier


class PurchaseRequestForm(forms.ModelForm):
    CATEGORY_CHOICES = [
        ("IT equipment", "IT equipment"),
        ("Office supplies", "Office supplies"),
        ("Marketing & Events", "Marketing & Events"),
        ("Software & SaaS", "Software & SaaS"),
        ("Freight & Logistics", "Freight & Logistics"),
    ]
    DEPARTMENT_CHOICES = [
        ("Marketing", "Marketing"),
        ("Finance", "Finance"),
        ("Engineering", "Engineering"),
        ("Operations", "Operations"),
    ]

    category = forms.ChoiceField(choices=CATEGORY_CHOICES, widget=forms.Select(attrs={"class": "form-select pf-input"}))
    department = forms.ChoiceField(choices=DEPARTMENT_CHOICES, widget=forms.Select(attrs={"class": "form-select pf-input"}))

    class Meta:
        model = PurchaseRequest
        fields = ["category", "department", "title", "quantity", "estimated_cost", "required_by", "justification"]
        widgets = {
            "title": forms.TextInput(attrs={"class": "form-control pf-input", "placeholder": "e.g., 6 x laptops (16GB RAM, 512GB SSD) for new design team members"}),
            "quantity": forms.NumberInput(attrs={"class": "form-control pf-input", "min": 1}),
            "estimated_cost": forms.NumberInput(attrs={"class": "form-control pf-input", "step": "0.01", "placeholder": "7800.00"}),
            "required_by": forms.DateInput(attrs={"class": "form-control pf-input", "type": "date"}),
            "justification": forms.Textarea(attrs={"class": "form-control pf-input", "rows": 3, "placeholder": "Why is this purchase needed?"}),
        }

    def clean_estimated_cost(self):
        cost = self.cleaned_data.get("estimated_cost")
        if cost is None or cost <= 0:
            raise forms.ValidationError("Estimated cost must be greater than $0.")
        return cost


class SupplierForm(forms.ModelForm):
    CATEGORY_CHOICES = [
        ("IT equipment", "IT equipment"),
        ("Office supplies", "Office supplies"),
        ("Marketing & Events", "Marketing & Events"),
        ("Software & SaaS", "Software & SaaS"),
        ("Freight & Logistics", "Freight & Logistics"),
    ]
    category = forms.ChoiceField(choices=CATEGORY_CHOICES, widget=forms.Select(attrs={"class": "form-select pf-input"}))

    class Meta:
        model = Supplier
        fields = ["name", "abn", "category", "contact_email", "default_lead_time_days", "status"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-control pf-input", "placeholder": "e.g., Apex Office Tech Pty Ltd"}),
            "abn": forms.TextInput(attrs={"class": "form-control pf-input", "placeholder": "51 824 753 556"}),
            "contact_email": forms.EmailInput(attrs={"class": "form-control pf-input", "placeholder": "quotes@supplier.com.au"}),
            "default_lead_time_days": forms.NumberInput(attrs={"class": "form-control pf-input", "min": 1}),
            "status": forms.Select(attrs={"class": "form-select pf-input"}),
        }

    def clean_name(self):
        name = " ".join(self.cleaned_data.get("name", "").split())
        if not name:
            raise forms.ValidationError("Supplier name is required.")
        duplicates = Supplier.objects.filter(name__iexact=name)
        if self.instance.pk:
            duplicates = duplicates.exclude(pk=self.instance.pk)
        if duplicates.exists():
            raise forms.ValidationError("A supplier with this name already exists.")
        return name

    def clean_abn(self):
        abn = self.cleaned_data.get("abn", "").strip()
        if abn:
            digits = abn.replace(" ", "")
            if not (digits.isdigit() and len(digits) == 11):
                raise forms.ValidationError("ABN must be 11 digits (spaces allowed).")
        return abn

    def clean_default_lead_time_days(self):
        days = self.cleaned_data.get("default_lead_time_days")
        if days is None or days < 1:
            raise forms.ValidationError("Lead time must be at least 1 day.")
        return days


SCORE_CHOICES = [(i, str(i)) for i in range(1, 6)]


class QuotationForm(forms.ModelForm):
    """Procurement records a supplier quotation against a request (at least two are needed to order)."""
    delivery_score = forms.TypedChoiceField(choices=SCORE_CHOICES, coerce=int, initial=4, label="Delivery (1-5)",
                                            widget=forms.Select(attrs={"class": "form-select pf-input"}))
    quality_score = forms.TypedChoiceField(choices=SCORE_CHOICES, coerce=int, initial=4, label="Quality (1-5)",
                                           widget=forms.Select(attrs={"class": "form-select pf-input"}))
    service_score = forms.TypedChoiceField(choices=SCORE_CHOICES, coerce=int, initial=4, label="Service (1-5)",
                                           widget=forms.Select(attrs={"class": "form-select pf-input"}))

    class Meta:
        model = Quotation
        fields = ["supplier", "quoted_price", "lead_time_days", "delivery_score", "quality_score", "service_score"]
        widgets = {
            "supplier": forms.Select(attrs={"class": "form-select pf-input"}),
            "quoted_price": forms.NumberInput(attrs={"class": "form-control pf-input", "step": "0.01", "placeholder": "5200.00"}),
            "lead_time_days": forms.NumberInput(attrs={"class": "form-control pf-input", "min": 1}),
        }

    def __init__(self, *args, purchase_request=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.purchase_request = purchase_request
        qs = Supplier.objects.filter(status__in=["ACTIVE", "PROBATION"]).order_by("name")
        if purchase_request is not None:
            qs = qs.exclude(quotations__purchase_request=purchase_request)
        self.fields["supplier"].queryset = qs

    def clean_quoted_price(self):
        price = self.cleaned_data.get("quoted_price")
        if price is None or price <= 0:
            raise forms.ValidationError("Quoted price must be greater than $0.")
        return price

    def clean_lead_time_days(self):
        days = self.cleaned_data.get("lead_time_days")
        if days is None or days < 1:
            raise forms.ValidationError("Lead time must be at least 1 day.")
        return days


RATING_CHOICES = [("", "Select 1-5")] + SCORE_CHOICES


class DeliveryRatingForm(forms.Form):
    """Procurement confirms delivery and rates the supplier (each 1-5)."""
    delivery_rating = forms.TypedChoiceField(choices=RATING_CHOICES, coerce=int, label="On-time delivery",
                                             widget=forms.Select(attrs={"class": "form-select pf-input"}))
    quality_rating = forms.TypedChoiceField(choices=RATING_CHOICES, coerce=int, label="Quality of goods",
                                            widget=forms.Select(attrs={"class": "form-select pf-input"}))
    price_rating = forms.TypedChoiceField(choices=RATING_CHOICES, coerce=int, label="Price vs quote",
                                          widget=forms.Select(attrs={"class": "form-select pf-input"}))
    responsiveness_rating = forms.TypedChoiceField(choices=RATING_CHOICES, coerce=int, label="Responsiveness",
                                                   widget=forms.Select(attrs={"class": "form-select pf-input"}))
    comment = forms.CharField(required=False, label="Comment",
                              widget=forms.Textarea(attrs={"class": "form-control pf-input", "rows": 2}))
