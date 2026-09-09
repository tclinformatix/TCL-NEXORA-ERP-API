from ..base.views import ProjectFinancialReportViewSet
from .utils import ProjectBudgetVsActualReport


class ProjectBudgetVsActualReportViewSet(ProjectFinancialReportViewSet):
    """B2 — Budget vs Committed vs Actual."""

    report_class = ProjectBudgetVsActualReport
