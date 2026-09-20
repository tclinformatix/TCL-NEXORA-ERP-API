from ..base.views import ProcurementReportViewSet
from .utils import VendorAdvanceRegisterReport


class VendorAdvanceRegisterReportViewSet(ProcurementReportViewSet):
    """B8 — Vendor Advance Register & Aging."""

    report_class = VendorAdvanceRegisterReport
