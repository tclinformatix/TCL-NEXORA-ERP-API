from ..base.views import ProjectAnalyticsReportViewSet
from .utils import ProjectProgressReport


class ProjectProgressReportViewSet(ProjectAnalyticsReportViewSet):
    """D2 — Physical & Financial Progress."""

    report_class = ProjectProgressReport
