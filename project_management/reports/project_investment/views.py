from ..base.views import ProjectFinancialReportViewSet
from .utils import ProjectInvestmentReport


class ProjectInvestmentReportViewSet(ProjectFinancialReportViewSet):
    """A4 — Investment & Funding Position."""

    report_class = ProjectInvestmentReport
