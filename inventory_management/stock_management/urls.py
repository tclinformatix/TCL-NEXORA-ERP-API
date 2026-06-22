from django.urls import path, include
from rest_framework.routers import DefaultRouter

from inventory_management.stock_management.views.stock_views import (
    WarehouseStockBalanceViewSet, InventoryStockLedgerViewSet,
)
from inventory_management.stock_management.views.analytics_views import (
    InventoryAnalyticsViewSet,
)

app_name = 'stock_management'

router = DefaultRouter()
router.register(r'balance', viewset=WarehouseStockBalanceViewSet, basename='stock-balance')
router.register(r'ledger', viewset=InventoryStockLedgerViewSet, basename='stock-ledger')
router.register(r'analytics', viewset=InventoryAnalyticsViewSet, basename='stock-analytics')

urlpatterns = [
    path('', include(router.urls)),
]
