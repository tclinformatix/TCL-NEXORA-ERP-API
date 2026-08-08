from ..base.views import ProjectReportViewSet
from .utils import ProjectTypeReport


class ProjectTypeReportViewSet(ProjectReportViewSet):
    """Masters — Project Types."""

    report_class = ProjectTypeReport
    permission_feature = 'project-types'
