"""
Inventory report routes.

Each report exposes the same three endpoints under its slug::

    GET  reports/<slug>/preview/   JSON sections for the on-screen hub
    GET  reports/<slug>/pdf/       inline PDF (opens in a new browser tab)
    GET  reports/<slug>/excel/     .xlsx download (live formulas + charts)

Mounted at ``/api/inventory-management/reports/``.
"""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .catalogue.views import InventoryReportCatalogueViewSet
from .adjustment_register.views import AdjustmentRegisterReportViewSet
from .ageing.views import StockAgeingReportViewSet
from .abc_analysis.views import ABCAnalysisReportViewSet
from .batch_expiry.views import BatchExpiryReportViewSet
from .bin.views import BinReportViewSet
from .consumption.views import ConsumptionReportViewSet
from .count_variance.views import CountVarianceReportViewSet
from .dead_stock.views import DeadStockReportViewSet
from .gl_reconciliation.views import GLReconciliationReportViewSet
from .grn_register.views import GRNRegisterReportViewSet
from .item_category.views import ItemCategoryReportViewSet
from .item_master.views import ItemMasterReportViewSet
from .item_subcategory.views import ItemSubCategoryReportViewSet
from .qc_register.views import QCRegisterReportViewSet
from .reorder.views import ReorderReportViewSet
from .reserved_stock.views import ReservedStockReportViewSet
from .serial_register.views import SerialRegisterReportViewSet
from .turnover.views import TurnoverReportViewSet
from .ledger_register.views import LedgerRegisterReportViewSet
from .stock_card.views import StockCardReportViewSet
from .stock_on_hand.views import StockOnHandReportViewSet
from .stock_summary.views import StockSummaryReportViewSet
from .transfer_register.views import TransferRegisterReportViewSet
from .uom.views import UOMReportViewSet
from .valuation.views import ValuationReportViewSet
from .warehouse.views import WarehouseReportViewSet
from .warehouse_distribution.views import WarehouseDistributionReportViewSet

app_name = 'inventory_reports'

router = DefaultRouter()

# Hub metadata (report catalogue + filter option sources)
router.register(r'catalogue', viewset=InventoryReportCatalogueViewSet, basename='inventory-report-catalogue')

# Group A — Position & Valuation
router.register(r'stock-on-hand', viewset=StockOnHandReportViewSet, basename='report-stock-on-hand')
router.register(r'valuation', viewset=ValuationReportViewSet, basename='report-valuation')
router.register(r'ageing', viewset=StockAgeingReportViewSet, basename='report-ageing')
router.register(r'warehouse-distribution', viewset=WarehouseDistributionReportViewSet,
                basename='report-warehouse-distribution')

# Group B — Movement & Activity
router.register(r'stock-summary', viewset=StockSummaryReportViewSet, basename='report-stock-summary')
router.register(r'ledger-register', viewset=LedgerRegisterReportViewSet, basename='report-ledger-register')
router.register(r'stock-card', viewset=StockCardReportViewSet, basename='report-stock-card')
router.register(r'consumption', viewset=ConsumptionReportViewSet, basename='report-consumption')
router.register(r'grn-register', viewset=GRNRegisterReportViewSet, basename='report-grn-register')
router.register(r'transfer-register', viewset=TransferRegisterReportViewSet,
                basename='report-transfer-register')
router.register(r'adjustment-register', viewset=AdjustmentRegisterReportViewSet,
                basename='report-adjustment-register')

# Group C — Control & Exception
router.register(r'reorder', viewset=ReorderReportViewSet, basename='report-reorder')
router.register(r'dead-stock', viewset=DeadStockReportViewSet, basename='report-dead-stock')
router.register(r'count-variance', viewset=CountVarianceReportViewSet,
                basename='report-count-variance')
router.register(r'qc-register', viewset=QCRegisterReportViewSet, basename='report-qc-register')
router.register(r'batch-expiry', viewset=BatchExpiryReportViewSet, basename='report-batch-expiry')
router.register(r'serial-register', viewset=SerialRegisterReportViewSet,
                basename='report-serial-register')
router.register(r'reserved-stock', viewset=ReservedStockReportViewSet,
                basename='report-reserved-stock')

# Group D — Analysis & Financial
router.register(r'abc-analysis', viewset=ABCAnalysisReportViewSet, basename='report-abc-analysis')
router.register(r'turnover', viewset=TurnoverReportViewSet, basename='report-turnover')
router.register(r'gl-reconciliation', viewset=GLReconciliationReportViewSet,
                basename='report-gl-reconciliation')

# Group E — Masters & Setup
router.register(r'uom', viewset=UOMReportViewSet, basename='report-uom')
router.register(r'item-category', viewset=ItemCategoryReportViewSet, basename='report-item-category')
router.register(r'item-subcategory', viewset=ItemSubCategoryReportViewSet,
                basename='report-item-subcategory')
router.register(r'item-master', viewset=ItemMasterReportViewSet, basename='report-item-master')
router.register(r'warehouse', viewset=WarehouseReportViewSet, basename='report-warehouse')
router.register(r'bin', viewset=BinReportViewSet, basename='report-bin')

urlpatterns = [
    path('', include(router.urls)),
]
