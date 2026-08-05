from ..base.views import RequisitionReportViewSet
from .utils import PendingProcurementReport


class PendingProcurementReportViewSet(RequisitionReportViewSet):
    """D3 — Pending Procurement (Not Yet Ordered)."""

    report_class = PendingProcurementReport
