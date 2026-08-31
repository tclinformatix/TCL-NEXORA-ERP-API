from ..base.views import ProjectFinancialReportViewSet
from .utils import ProjectWIPReport


class ProjectWIPReportViewSet(ProjectFinancialReportViewSet):
    """A6 — Work in Progress."""

    report_class = ProjectWIPReport
