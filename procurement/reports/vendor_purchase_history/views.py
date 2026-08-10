from ..base.views import ProcurementReportViewSet
from .utils import VendorPurchaseHistoryReport


class VendorPurchaseHistoryReportViewSet(ProcurementReportViewSet):
    """B1 — Vendor Purchase History."""

    report_class = VendorPurchaseHistoryReport
