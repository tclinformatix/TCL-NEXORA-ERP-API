from ..base.views import ProjectReportViewSet
from .utils import ProjectReport


class ProjectListReportViewSet(ProjectReportViewSet):
    """Masters — Projects."""

    report_class = ProjectReport
    permission_feature = 'project'
