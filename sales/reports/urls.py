"""
Sales report routes. Each report exposes the same three endpoints under its slug::

    GET  reports/<slug>/preview/   JSON sections for the on-screen hub
    GET  reports/<slug>/pdf/       inline PDF (opens in a new browser tab)
    GET  reports/<slug>/excel/     .xlsx download (live formulas + charts)

Mounted at ``/api/sales/reports/`` (``sales/urls.py``).
"""

from rest_framework.routers import DefaultRouter

from .ar_ageing.views import ARAgeingReportViewSet
from .base.lookup_views import SalesReportLookupViewSet
from .catalogue.views import SalesReportCatalogueViewSet
from .collection_efficiency.views import CollectionEfficiencyReportViewSet
from .customer_statement.views import CustomerStatementReportViewSet
from .delivered_not_invoiced.views import DeliveredNotInvoicedReportViewSet
from .delivery_register.views import DeliveryRegisterReportViewSet
from .dso.views import DSOReportViewSet
from .intercompany_elimination.views import IntercompanyEliminationReportViewSet
from .intercompany_reconciliation.views import IntercompanyReconciliationReportViewSet
from .note_register.views import NoteRegisterReportViewSet
from .open_orders.views import OpenOrdersReportViewSet
from .output_vat_register.views import OutputVATRegisterReportViewSet
from .price_list_audit.views import PriceListAuditReportViewSet
from .quotation_conversion.views import QuotationConversionReportViewSet
from .sales_analysis.views import SalesAnalysisReportViewSet
from .sales_register.views import SalesRegisterReportViewSet

router = DefaultRouter()

# Hub metadata (report catalogue + filter option sources)
router.register(r'catalogue', SalesReportCatalogueViewSet, basename='sales-report-catalogue')
router.register(r'lookups', SalesReportLookupViewSet, basename='sales-report-lookups')

REPORT_VIEWSETS = {
    'quotation-conversion': QuotationConversionReportViewSet,
    'price-list-audit': PriceListAuditReportViewSet,
    'open-orders': OpenOrdersReportViewSet,
    'delivery-register': DeliveryRegisterReportViewSet,
    'delivered-not-invoiced': DeliveredNotInvoicedReportViewSet,
    'sales-register': SalesRegisterReportViewSet,
    'sales-analysis': SalesAnalysisReportViewSet,
    'output-vat-register': OutputVATRegisterReportViewSet,
    'note-register': NoteRegisterReportViewSet,
    'ar-ageing': ARAgeingReportViewSet,
    'customer-statement': CustomerStatementReportViewSet,
    'dso': DSOReportViewSet,
    'collection-efficiency': CollectionEfficiencyReportViewSet,
    'intercompany-reconciliation': IntercompanyReconciliationReportViewSet,
    'intercompany-elimination': IntercompanyEliminationReportViewSet,
}
for slug, viewset in REPORT_VIEWSETS.items():
    router.register(slug, viewset, basename=f'sales-report-{slug}')

urlpatterns = router.urls
