from ..base.views import RequisitionReportViewSet
from .utils import POTraceabilityReport


class POTraceabilityReportViewSet(RequisitionReportViewSet):
    """D2 — Requisition -> Purchase Order Traceability."""

    report_class = POTraceabilityReport
