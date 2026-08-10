from ..base.views import ProcurementReportViewSet
from .utils import VendorPerformanceReport


class VendorPerformanceReportViewSet(ProcurementReportViewSet):
    """B2 — Vendor Performance."""

    report_class = VendorPerformanceReport
