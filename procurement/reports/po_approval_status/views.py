from ..base.views import ProcurementReportViewSet
from .utils import POApprovalStatusReport


class POApprovalStatusReportViewSet(ProcurementReportViewSet):
    """B4 — PO Approval Status & TAT."""

    report_class = POApprovalStatusReport
