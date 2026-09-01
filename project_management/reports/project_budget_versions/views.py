from ..base.views import ProjectFinancialReportViewSet
from .utils import ProjectBudgetVersionsReport


class ProjectBudgetVersionsReportViewSet(ProjectFinancialReportViewSet):
    """B3 — Budget Version Comparison."""

    report_class = ProjectBudgetVersionsReport
