"""
URL configuration for nexora_erp project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path,include

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/auth/', include('authentication.urls')),
    path('api/audit/', include('audit.urls')),
    path('api/sync_consumer/', include('sync_consumer.urls')),
    path('api/permission_manager/', include('permission_manager.urls')),
    path('api/analytics/', include('analytics.urls')),
    path('api/ai-access/', include('ai_access.urls')),
    path('api/accounting/', include('accounting.urls')),
    path('api/project-management/',view=include('project_management.urls')),
    path('api/inventory-management/',view=include('inventory_management.urls')),
    path('api/system-manager/',view=include('system_manager.urls')),
    path('api/requisition-management/',view=include('requisition_management.urls')),
    path('api/asset-management/',view=include('asset_management.urls')),
    path('api/procurement/', include('procurement.urls')),
    path('api/customer-management/', include('customer_management.urls')),
    path('api/sales/', include('sales.urls')),
    path('api/production/', include('production.urls')),
    path('api/intercompany/', include('accounting.intercompany.urls')),
    path('api/supplier-management/', include('supplier_management.urls')),
    path('api/vendor-management/', include('supplier_management.urls_vendor')),
    # NOTE: `bulk_operations` is an engine, not a route. Each module mounts its own
    # `<entity>/bulk` viewset in its own urls.py so permissions stay per-feature.

]
