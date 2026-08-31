from ..base.views import ProjectFinancialReportViewSet
from .utils import ProjectCashflowReport


class ProjectCashflowReportViewSet(ProjectFinancialReportViewSet):
    """A8 — Project Cash Flow, plan against actual."""

    report_class = ProjectCashflowReport
