from ..base.views import ProcurementReportViewSet
from .utils import SpendAnalysisReport


class SpendAnalysisReportViewSet(ProcurementReportViewSet):
    """D1 — Purchase Spend Analysis."""

    report_class = SpendAnalysisReport
