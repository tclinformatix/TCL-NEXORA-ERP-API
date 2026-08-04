from django.urls import path, include
from rest_framework.routers import DefaultRouter

from inventory_management.stock_adjustment.views.stock_adjustment_views import StockAdjustmentViewSet
from inventory_management.stock_adjustment.views.physical_count_views import PhysicalCountViewSet
from inventory_management.stock_adjustment.views.reason_account_views import (
    StockAdjustmentReasonAccountViewSet,
)
from inventory_management.stock_adjustment.reports.adjustment_receipt.views import (
    StockAdjustmentReceiptExportViewSet,
)

app_name = 'stock_adjustment'

router = DefaultRouter()
# A sibling prefix, not `stock-adjustment/export` — that would be resolved as
# `stock-adjustment/{pk}` by the router instead (same trap GRN's urls.py documents).
router.register(r'stock-adjustment-export', viewset=StockAdjustmentReceiptExportViewSet,
                basename='stock-adjustment-export')
router.register(r'stock-adjustment', viewset=StockAdjustmentViewSet, basename='stock-adjustment')
router.register(r'physical-count', viewset=PhysicalCountViewSet, basename='physical-count')
router.register(r'reason-account', viewset=StockAdjustmentReasonAccountViewSet,
                basename='stock-adjustment-reason-account')

urlpatterns = [
    path('', include(router.urls)),
]
