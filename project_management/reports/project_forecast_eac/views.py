from ..base.views import ProjectFinancialReportViewSet
from .utils import ProjectForecastEACReport


class ProjectForecastEACReportViewSet(ProjectFinancialReportViewSet):
    """B5 — Forecast at Completion (EVM)."""

    report_class = ProjectForecastEACReport
