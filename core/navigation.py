from functools import wraps
from django.core.exceptions import PermissionDenied
from django.contrib.auth.decorators import login_required

# Top horizontal nav items aligned with Figma UI Kit + Sujan's Supplier/Scorecard modules
MENU_CONFIG = [
    {
        "key": "my_requests",
        "label": "My Requests",
        "url_name": "my_requests",
        "icon": "bi-file-earmark-text",
        "groups": {"Requester", "Line Manager", "Procurement", "Finance / Exec"},
    },
    {
        "key": "new_request",
        "label": "New Request",
        "url_name": "request_create",
        "icon": "bi-plus-circle",
        "groups": {"Requester", "Line Manager", "Procurement", "Finance / Exec"},
    },
    {
        "key": "approval_queue",
        "label": "Approval Queue",
        "url_name": "approval_queue",
        "icon": "bi-check2-square",
        "groups": {"Line Manager", "Finance / Exec", "Admin"},
    },
    {
        "key": "suppliers",
        "label": "Suppliers",
        "url_name": "supplier_list",
        "icon": "bi-building",
        "groups": {"Procurement", "Admin"},
    },
    {
        "key": "quotations_scorecard",
        "label": "Quotations & Scorecard",
        "url_name": "quotation_list",
        "icon": "bi-bar-chart-line",
        "groups": {"Procurement", "Admin"},
    },
    {
        "key": "analytics_dashboard",
        "label": "Dashboard",
        "url_name": "analytics_dashboard",
        "icon": "bi-graph-up",
        "groups": {"Line Manager", "Procurement", "Finance / Exec", "Admin"},
    },
    {
        "key": "audit_log",
        "label": "Audit Log",
        "url_name": "audit_log",
        "icon": "bi-shield-check",
        "groups": {"Finance / Exec", "Admin"},
    },
]


def get_menu_for_user(user, current_url_name=None):
    if not user or not user.is_authenticated:
        return []
    user_groups = set(user.groups.values_list("name", flat=True))
    visible_items = []
    for item in MENU_CONFIG:
        if item["groups"] & user_groups:
            entry = dict(item)
            entry["active"] = (item["url_name"] == current_url_name)
            visible_items.append(entry)
    return visible_items


def role_required(*allowed_groups):
    allowed_set = set(allowed_groups)

    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def _wrapped_view(request, *args, **kwargs):
            user_groups = set(request.user.groups.values_list("name", flat=True))
            if not (user_groups & allowed_set):
                raise PermissionDenied("You do not have permission to access this screen.")
            return view_func(request, *args, **kwargs)

        return _wrapped_view

    return decorator
