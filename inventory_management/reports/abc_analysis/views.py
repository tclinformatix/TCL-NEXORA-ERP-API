from ..base.views import InventoryReportViewSet
from .utils import ABCAnalysisReport


class ABCAnalysisReportViewSet(InventoryReportViewSet):
    """D1 — ABC Analysis (Pareto)."""

    report_class = ABCAnalysisReport
