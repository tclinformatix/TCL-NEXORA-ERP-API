from django.urls import path

from .views import PermissionRegistryView

urlpatterns = [
    # Read by HRM's `manage.py reconcile_permissions`. Service-signed.
    path('permission-registry/', PermissionRegistryView.as_view(), name='permission-registry'),
]
