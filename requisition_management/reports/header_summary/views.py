from ..base.views import RequisitionReportViewSet
from .utils import HeaderSummaryReport


class HeaderSummaryReportViewSet(RequisitionReportViewSet):
    """A3 — Requisition Summary Register."""

    report_class = HeaderSummaryReport
