from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import path
from core import views, reports

urlpatterns = [
    path("admin/", admin.site.urls),
    path("login/", auth_views.LoginView.as_view(template_name="registration/login.html", redirect_authenticated_user=True), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),

    # Role-aware landing redirect
    path("", views.dashboard, name="dashboard"),

    # Requester & Shared Request Screens (Figma Screens 2, 3, 5)
    path("requests/", views.my_requests, name="my_requests"),
    path("requests/new/", views.request_create, name="request_create"),
    path("requests/<str:code>/", views.request_detail, name="request_detail"),

    # Manager & Finance Approval Queue (Figma Screen 4 & 5)
    path("approvals/", views.approval_queue, name="approval_queue"),

    # Procurement Supplier & Weighted Scorecard Modules (Sujan's Modules in UI Kit)
    path("suppliers/", views.supplier_list, name="supplier_list"),
    path("suppliers/new/", views.supplier_create, name="supplier_create"),
    path("suppliers/<int:pk>/edit/", views.supplier_edit, name="supplier_edit"),
    path("suppliers/<int:pk>/status/", views.supplier_status, name="supplier_status"),
    path("quotations/", views.quotation_scorecard, name="quotation_list"),

    # Analytics dashboard and CSV exports (Sujan - Database & Analytics)
    path("dashboard/", reports.analytics_dashboard, name="analytics_dashboard"),
    path("dashboard/export/requests.csv", reports.export_requests_csv, name="export_requests"),
    path("dashboard/export/suppliers.csv", reports.export_supplier_summary_csv, name="export_suppliers"),

    # Governance & Audit Log
    path("audit-log/", views.audit_log, name="audit_log"),
]
