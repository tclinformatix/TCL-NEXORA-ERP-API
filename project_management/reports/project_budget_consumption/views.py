from ..base.views import ProjectFinancialReportViewSet
from .utils import ProjectBudgetConsumptionReport


class ProjectBudgetConsumptionReportViewSet(ProjectFinancialReportViewSet):
    """B1 — Budget Consumption (BOQ Utilisation)."""

    report_class = ProjectBudgetConsumptionReport
