from .navigation import get_menu_for_user
from .models import PurchaseRequest


def navigation_context(request):
    current_url_name = (
        request.resolver_match.url_name
        if getattr(request, "resolver_match", None)
        else None
    )
    user = getattr(request, "user", None)
    user_groups = (
        set(user.groups.values_list("name", flat=True))
        if user and user.is_authenticated
        else set()
    )
    pending_count = PurchaseRequest.objects.filter(status="SUBMITTED").count() if user and user.is_authenticated else 0
    return {
        "menu_items": get_menu_for_user(user, current_url_name),
        "user_groups": user_groups,
        "primary_role": next(iter(user_groups), "Staff"),
        "pending_badge_count": pending_count,
    }
