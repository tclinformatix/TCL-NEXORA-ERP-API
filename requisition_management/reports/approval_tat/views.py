from ..base.views import RequisitionReportViewSet
from .utils import ApprovalTATReport


class ApprovalTATReportViewSet(RequisitionReportViewSet):
    """B2 — Approval Cycle Time (TAT)."""

    report_class = ApprovalTATReport
