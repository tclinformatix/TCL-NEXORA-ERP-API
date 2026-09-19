from ..base.views import ProcurementReportViewSet
from .utils import VendorStatementReport


class VendorStatementReportViewSet(ProcurementReportViewSet):
    """B5 — Vendor Statement of Account."""

    report_class = VendorStatementReport
