from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .manage_inventory.views import (
    uom_views, item_category_views, item_subcategory_views, item_views, item_analytics
)
from .warehouse_management.views import WarehouseViewSet

app_name = 'inventory_management'

router = DefaultRouter()

router.register(r'uom', viewset=uom_views.UnitOfMeasureViewSet, basename='uom')
router.register(r'item-category', viewset=item_category_views.ItemCategoryViewSet, basename='item-category')
router.register(r'item-subcategory', viewset=item_subcategory_views.ItemSubCategoryViewSet, basename='item-subcategory')
router.register(r'item', viewset=item_views.ItemViewSet, basename='item')
router.register('item-analytics', viewset=item_analytics.ItemAnalyticsViewSet, basename='item-analytics')
router.register(r'warehouses', viewset=WarehouseViewSet, basename='warehouse')

urlpatterns = [
    path('', include(router.urls)),
    path('receiving/', include('inventory_management.manage_material_recieve.urls')),
    path('stock/', include('inventory_management.stock_management.urls')),
    path('quality-control/', include('inventory_management.quality_control.urls')),
]
