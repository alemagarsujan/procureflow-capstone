from decimal import Decimal, InvalidOperation
from django import template

register = template.Library()


@register.filter
def money(value, places=0):
    """12345.6 -> '12,346' (places=0) or '12,345.60' (places=2); always a plain string, no locale settings needed."""
    try:
        return f"{Decimal(value):,.{int(places)}f}"
    except (InvalidOperation, TypeError, ValueError):
        return ""
