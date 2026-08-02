from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .manage_inventory.views import (
    uom_views, uom_conversion_views, item_category_views, item_subcategory_views,
    item_views, item_analytics, batch_views, serial_views
)
from .manage_inventory.bulk_upload.views.uom_bulk_views import UomBulkUploadViewSet
from .manage_inventory.bulk_upload.views.item_category_bulk_views import (
    ItemCategoryBulkUploadViewSet,
)
from .manage_inventory.bulk_upload.views.item_subcategory_bulk_views import (
    ItemSubCategoryBulkUploadViewSet,
)
from .manage_inventory.bulk_upload.views.item_bulk_views import ItemBulkUploadViewSet
from .warehouse_management.views.warehouse_views import WarehouseViewSet
from .warehouse_management.views.bin_location_views import BinLocationViewSet
from .warehouse_management.views.dashboard_views import InventoryDashboardViewSet

app_name = 'inventory_management'

router = DefaultRouter()

# Bulk-upload prefixes MUST be registered BEFORE their base prefix, or the router
# resolves "bulk" as a {pk} and every bulk route 404s. Same trap as
# `material_issue/urls.py`, where `lookups` has to come first.
router.register(r'uom/bulk', viewset=UomBulkUploadViewSet, basename='uom-bulk')
router.register(r'item-category/bulk', viewset=ItemCategoryBulkUploadViewSet,
                basename='item-category-bulk')
router.register(r'item-subcategory/bulk', viewset=ItemSubCategoryBulkUploadViewSet,
                basename='item-subcategory-bulk')
router.register(r'item/bulk', viewset=ItemBulkUploadViewSet, basename='item-bulk')

router.register(r'uom', viewset=uom_views.UnitOfMeasureViewSet, basename='uom')
router.register(r'uom-conversion', viewset=uom_conversion_views.UoMConversionViewSet, basename='uom-conversion')
router.register(r'item-category', viewset=item_category_views.ItemCategoryViewSet, basename='item-category')
router.register(r'item-subcategory', viewset=item_subcategory_views.ItemSubCategoryViewSet, basename='item-subcategory')
router.register(r'item', viewset=item_views.ItemViewSet, basename='item')
router.register('item-analytics', viewset=item_analytics.ItemAnalyticsViewSet, basename='item-analytics')
router.register(r'batch', viewset=batch_views.BatchViewSet, basename='batch')
router.register(r'serial', viewset=serial_views.SerialNumberViewSet, basename='serial')
router.register(r'warehouse', viewset=WarehouseViewSet, basename='warehouse')
router.register(r'bin-location', viewset=BinLocationViewSet, basename='bin-location')
router.register(r'inventory-dashboard', viewset=InventoryDashboardViewSet, basename='inventory-dashboard')

urlpatterns = [
    path('', include(router.urls)),
    path('receiving/', include('inventory_management.manage_material_recieve.urls')),
    path('stock/', include('inventory_management.stock_management.urls')),
    path('quality-control/', include('inventory_management.quality_control.urls')),
    path('issue/', include('inventory_management.material_issue.urls')),
    path('transfer/', include('inventory_management.stock_transfer.urls')),
    path('adjustment/', include('inventory_management.stock_adjustment.urls')),
    path('opening/', include('inventory_management.opening_stock.urls')),
    path('gl-reconciliation/', include('inventory_management.gl_reconciliation.urls')),
    path('reports/', include('inventory_management.reports.urls')),
    # WIP read/analytics relocated to project-management/wip/* (Phase 11)
]
