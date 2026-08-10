from ..base.views import ProcurementReportViewSet
from .utils import ABCAnalysisReport


class ABCAnalysisReportViewSet(ProcurementReportViewSet):
    """D2 — Procurement ABC Analysis."""

    report_class = ABCAnalysisReport
