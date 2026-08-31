from ..base.views import ProjectFinancialReportViewSet
from .utils import ProjectProfitabilityRankingReport


class ProjectProfitabilityRankingReportViewSet(ProjectFinancialReportViewSet):
    """A9 — Portfolio Profitability Ranking."""

    report_class = ProjectProfitabilityRankingReport
