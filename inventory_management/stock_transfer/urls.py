from django.urls import path, include
from rest_framework.routers import DefaultRouter

from inventory_management.stock_transfer.views.stock_transfer_views import StockTransferViewSet
from inventory_management.stock_transfer.reports.transfer_receipt.views import (
    StockTransferReceiptExportViewSet,
)

app_name = 'stock_transfer'

router = DefaultRouter()
# A sibling prefix, not `stock-transfer/export` — that would be resolved as
# `stock-transfer/{pk}` by the router instead (same trap GRN's urls.py documents).
router.register(r'stock-transfer-export', viewset=StockTransferReceiptExportViewSet,
                basename='stock-transfer-export')
router.register(r'stock-transfer', viewset=StockTransferViewSet, basename='stock-transfer')

urlpatterns = [
    path('', include(router.urls)),
]
