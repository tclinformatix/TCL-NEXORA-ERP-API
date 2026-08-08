from ..base.views import RequisitionReportViewSet
from .utils import RequesterActivityReport


class RequesterActivityReportViewSet(RequisitionReportViewSet):
    """E5 — Requester & Department Activity."""

    report_class = RequesterActivityReport
