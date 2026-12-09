from django import forms
from .models import PurchaseRequest, Supplier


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
