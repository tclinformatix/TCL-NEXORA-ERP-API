from django.urls import path, include
from rest_framework.routers import DefaultRouter

from inventory_management.stock_adjustment.views.stock_adjustment_views import StockAdjustmentViewSet
from inventory_management.stock_adjustment.views.physical_count_views import PhysicalCountViewSet

app_name = 'stock_adjustment'

router = DefaultRouter()
router.register(r'stock-adjustment', viewset=StockAdjustmentViewSet, basename='stock-adjustment')
router.register(r'physical-count', viewset=PhysicalCountViewSet, basename='physical-count')

urlpatterns = [
    path('', include(router.urls)),
]
