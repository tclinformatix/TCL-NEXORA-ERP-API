from ..base.views import ProjectFinancialReportViewSet
from .utils import ProjectCostSummaryReport


class ProjectCostSummaryReportViewSet(ProjectFinancialReportViewSet):
    """A3 — Project Cost Summary."""

    report_class = ProjectCostSummaryReport
