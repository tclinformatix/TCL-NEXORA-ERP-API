from ..base.views import ProjectReportViewSet
from .utils import WorkTypeReport


class WorkTypeReportViewSet(ProjectReportViewSet):
    """Masters — Work Types."""

    report_class = WorkTypeReport
    permission_feature = 'work-type'
