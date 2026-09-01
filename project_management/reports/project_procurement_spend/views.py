from ..base.views import ProjectAnalyticsReportViewSet
from .utils import ProjectProcurementSpendReport


class ProjectProcurementSpendReportViewSet(ProjectAnalyticsReportViewSet):
    """C3 — Project Procurement Spend."""

    report_class = ProjectProcurementSpendReport
