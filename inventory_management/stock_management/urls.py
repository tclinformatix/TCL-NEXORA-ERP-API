from django.urls import path, include
from rest_framework.routers import DefaultRouter

from inventory_management.stock_management.views.stock_views import (
    WarehouseStockBalanceViewSet, InventoryStockLedgerViewSet,
)

app_name = 'stock_management'

router = DefaultRouter()
router.register(r'balance', viewset=WarehouseStockBalanceViewSet, basename='stock-balance')
router.register(r'ledger', viewset=InventoryStockLedgerViewSet, basename='stock-ledger')

urlpatterns = [
    path('', include(router.urls)),
]
