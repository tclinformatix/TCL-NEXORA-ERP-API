from ..base.views import ProjectFinancialReportViewSet
from .utils import ProjectPnLReport


class ProjectPnLReportViewSet(ProjectFinancialReportViewSet):
    """A1 — Project Profit & Loss."""

    report_class = ProjectPnLReport
