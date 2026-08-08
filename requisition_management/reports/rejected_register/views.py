from ..base.views import RequisitionReportViewSet
from .utils import RejectedRegisterReport


class RejectedRegisterReportViewSet(RequisitionReportViewSet):
    """B3 — Rejected Requisition Register."""

    report_class = RejectedRegisterReport
