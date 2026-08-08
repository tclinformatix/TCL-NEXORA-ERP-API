from ..base.views import RequisitionReportViewSet
from .utils import TopItemsReport


class TopItemsReportViewSet(RequisitionReportViewSet):
    """E2 — Top Requisitioned Items (Pareto)."""

    report_class = TopItemsReport
