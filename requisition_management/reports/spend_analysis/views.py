from ..base.views import RequisitionReportViewSet
from .utils import SpendAnalysisReport


class SpendAnalysisReportViewSet(RequisitionReportViewSet):
    """E1 — Requisition Spend Analysis."""

    report_class = SpendAnalysisReport
