from ..base.views import ProcurementReportViewSet
from .utils import VendorOutstandingReport


class VendorOutstandingReportViewSet(ProcurementReportViewSet):
    """B3 — Outstanding Vendor Balances."""

    report_class = VendorOutstandingReport
