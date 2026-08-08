from ..base.views import ProjectReportViewSet
from .utils import WorkBreakdownReport


class WorkBreakdownReportViewSet(ProjectReportViewSet):
    """Masters — Work Breakdowns."""

    report_class = WorkBreakdownReport
    permission_feature = 'work-breakdown'
