from ..base.views import ProjectAnalyticsReportViewSet
from .utils import ProjectScorecardReport


class ProjectScorecardReportViewSet(ProjectAnalyticsReportViewSet):
    """D3 — Project Scorecard (executive one-pager)."""

    report_class = ProjectScorecardReport
