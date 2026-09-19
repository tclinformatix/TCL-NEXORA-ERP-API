from django.urls import path, include
from rest_framework.routers import DefaultRouter

# ── Existing ──────────────────────────────────────────────────────────────────
from procurement.purchase_order.views.requisition_raised_for_po_views import (
    RequisitionRaisedForPOViewSet,
)

# ── Purchase Order ────────────────────────────────────────────────────────────
from procurement.purchase_order.views.purchase_order_views import PurchaseOrderViewSet
from procurement.purchase_order.views.purchase_order_line_item_views import (
    PurchaseOrderLineItemViewSet,
)

# ── RFQ ───────────────────────────────────────────────────────────────────────
from procurement.rfq.views.rfq_views import RFQViewSet
from procurement.rfq.views.rfq_line_item_views import RFQLineItemViewSet
from procurement.rfq.views.supplier_quotation_views import SupplierQuotationViewSet
from procurement.rfq.views.supplier_quotation_line_item_views import (
    SupplierQuotationLineItemViewSet,
)
from procurement.rfq.views.quotation_comparison_views import QuotationComparisonViewSet

# ── Reports ───────────────────────────────────────────────────────────────────
from procurement.reports.comparative_statement.views import ComparativeStatementExportViewSet
from procurement.reports.purchase_order.views import PurchaseOrderExportViewSet
from procurement.reports.payables.views import PayablesReportViewSet

# ── Transaction Log ───────────────────────────────────────────────────────────
from procurement.transaction_log.views.transaction_log_views import TransactionLogViewSet
from procurement.terms_and_conditions.views import TermsandConditionsViewset


from .utility_views.utility_views import ProcurementManagementUtilityViewset

router = DefaultRouter()

# Existing
router.register(
    r'purchase-order/raised-for-po',
    RequisitionRaisedForPOViewSet,
    basename='raised-for-po',
)

# Purchase Order management
router.register(
    r'purchase-order/purchase-orders',
    PurchaseOrderViewSet,
    basename='purchase-order',
)
router.register(
    r'purchase-order/line-items',
    PurchaseOrderLineItemViewSet,
    basename='po-line-item',
)

# RFQ management
router.register(
    r'rfq/rfqs',
    RFQViewSet,
    basename='rfq',
)
router.register(
    r'rfq/rfq-line-items',
    RFQLineItemViewSet,
    basename='rfq-line-item',
)
router.register(
    r'rfq/supplier-quotations',
    SupplierQuotationViewSet,
    basename='supplier-quotation',
)
router.register(
    r'rfq/supplier-quotation-line-items',
    SupplierQuotationLineItemViewSet,
    basename='sq-line-item',
)
router.register(
    r'rfq/comparisons',
    QuotationComparisonViewSet,
    basename='quotation-comparison',
)

# Reports
router.register(
    r'reports/comparative-statement-export',
    ComparativeStatementExportViewSet,
    basename='comparative-statement-export',
)

router.register(
    r'reports/purchase-order-export',
    PurchaseOrderExportViewSet,
    basename='purchase-order-export',
)

router.register(
    r'reports/payables-report',
    PayablesReportViewSet,
    basename='payables-report',
)

# Transaction log
router.register(
    r'transaction-log',
    TransactionLogViewSet,
    basename='transaction-log',
)

# Terms and Conditions
router.register(
    r'terms-and-conditions',
    TermsandConditionsViewset,
    basename='terms-and-conditions'
)

router.register(
    r'utils',
    ProcurementManagementUtilityViewset,
    basename='procurement_management_utility'
)


urlpatterns = [
    path('', include(router.urls)),
    path('', include('procurement.purchase_payable.urls')),
    path('', include('procurement.purchase_debit_note.urls')),
    path('', include('procurement.vendor_bill.urls')),
    path('', include('procurement.vendor_advance.urls')),
    path('reports/', include('procurement.reports.urls')),
]
