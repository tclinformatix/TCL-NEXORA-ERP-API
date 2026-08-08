from ..base.views import RequisitionReportViewSet
from .utils import ApprovalStatusReport


class ApprovalStatusReportViewSet(RequisitionReportViewSet):
    """B1 — Requisition Approval Status."""

    report_class = ApprovalStatusReport
