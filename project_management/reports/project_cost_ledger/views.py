from ..base.views import ProjectFinancialReportViewSet
from .utils import ProjectCostLedgerReport


class ProjectCostLedgerReportViewSet(ProjectFinancialReportViewSet):
    """A2 — Project Cost Ledger."""

    report_class = ProjectCostLedgerReport
