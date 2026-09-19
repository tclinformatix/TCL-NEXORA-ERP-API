"""
Procurement report routes.

Each report exposes the same three endpoints under its slug::

    GET  reports/<slug>/preview/   JSON sections for the on-screen hub
    GET  reports/<slug>/pdf/       inline PDF (opens in a new browser tab)
    GET  reports/<slug>/excel/     .xlsx download (live formulas + charts)

Mounted at ``/api/procurement/reports/``. Distinct from the pre-existing,
single-document exporters registered directly in ``procurement/urls.py``
(``reports/purchase-order-export``, ``reports/comparative-statement-export``,
``reports/payables-report``) — those are untouched by this hub.
"""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .base.lookup_views import ProcurementReportLookupViewSet
from .catalogue.views import ProcurementReportCatalogueViewSet
from .po_status.views import POStatusReportViewSet
from .po_line_register.views import POLineRegisterReportViewSet
from .requisition_pipeline.views import RequisitionPipelineReportViewSet
from .po_approval_status.views import POApprovalStatusReportViewSet
from .commitment.views import CommitmentReportViewSet
from .vendor_purchase_history.views import VendorPurchaseHistoryReportViewSet
from .vendor_performance.views import VendorPerformanceReportViewSet
from .vendor_outstanding.views import VendorOutstandingReportViewSet
from .vendor_statement.views import VendorStatementReportViewSet
from .bill_payment_history.views import BillPaymentHistoryReportViewSet
from .delivery_bill_statement.views import DeliveryBillStatementReportViewSet
from .vendor_advance_register.views import VendorAdvanceRegisterReportViewSet
from .gr_ir_reconciliation.views import GRIRReconciliationReportViewSet
from .goods_receipt.views import GoodsReceiptReportViewSet
from .delivery_challan.views import DeliveryChallanReportViewSet
from .open_deliveries.views import OpenDeliveriesReportViewSet
from .price_variance.views import PriceVarianceReportViewSet
from .spend_analysis.views import SpendAnalysisReportViewSet
from .abc_analysis.views import ABCAnalysisReportViewSet
from .price_trend.views import PriceTrendReportViewSet

app_name = 'procurement_reports'

router = DefaultRouter()

# Hub metadata (report catalogue + filter option sources)
router.register(r'catalogue', viewset=ProcurementReportCatalogueViewSet,
                basename='procurement-report-catalogue')
router.register(r'lookups', viewset=ProcurementReportLookupViewSet,
                basename='procurement-report-lookups')

# Group A — Purchase Orders & Pipeline
router.register(r'po-status', viewset=POStatusReportViewSet,
                basename='report-po-status')
router.register(r'po-line-register', viewset=POLineRegisterReportViewSet,
                basename='report-po-line-register')
router.register(r'requisition-pipeline', viewset=RequisitionPipelineReportViewSet,
                basename='report-requisition-pipeline')
router.register(r'po-approval-status', viewset=POApprovalStatusReportViewSet,
                basename='report-po-approval-status')
router.register(r'commitment', viewset=CommitmentReportViewSet,
                basename='report-commitment')

# Group B — Vendors & Payables
router.register(r'vendor-purchase-history', viewset=VendorPurchaseHistoryReportViewSet,
                basename='report-vendor-purchase-history')
router.register(r'vendor-performance', viewset=VendorPerformanceReportViewSet,
                basename='report-vendor-performance')
router.register(r'vendor-outstanding', viewset=VendorOutstandingReportViewSet,
                basename='report-vendor-outstanding')
router.register(r'gr-ir-reconciliation', viewset=GRIRReconciliationReportViewSet,
                basename='report-gr-ir-reconciliation')
router.register(r'vendor-statement', viewset=VendorStatementReportViewSet,
                basename='report-vendor-statement')
router.register(r'bill-payment-history', viewset=BillPaymentHistoryReportViewSet,
                basename='report-bill-payment-history')
router.register(r'delivery-bill-statement', viewset=DeliveryBillStatementReportViewSet,
                basename='report-delivery-bill-statement')
router.register(r'vendor-advance-register', viewset=VendorAdvanceRegisterReportViewSet,
                basename='report-vendor-advance-register')

# Group C — Receiving & Invoicing
router.register(r'goods-receipt', viewset=GoodsReceiptReportViewSet,
                basename='report-goods-receipt')
router.register(r'delivery-challan', viewset=DeliveryChallanReportViewSet,
                basename='report-delivery-challan')
router.register(r'open-deliveries', viewset=OpenDeliveriesReportViewSet,
                basename='report-open-deliveries')
router.register(r'price-variance', viewset=PriceVarianceReportViewSet,
                basename='report-price-variance')

# Group D — Spend & Analysis
router.register(r'spend-analysis', viewset=SpendAnalysisReportViewSet,
                basename='report-spend-analysis')
router.register(r'abc-analysis', viewset=ABCAnalysisReportViewSet,
                basename='report-abc-analysis')
router.register(r'price-trend', viewset=PriceTrendReportViewSet,
                basename='report-price-trend')

urlpatterns = [
    path('', include(router.urls)),
]
