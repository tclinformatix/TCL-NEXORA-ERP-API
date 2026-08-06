from ..base.views import RequisitionReportViewSet
from .utils import TrendReport


class TrendReportViewSet(RequisitionReportViewSet):
    """E3 — Requisition Trend."""

    report_class = TrendReport
