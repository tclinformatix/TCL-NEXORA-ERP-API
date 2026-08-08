from ..base.views import ProjectReportViewSet
from .utils import ProjectWorksReport


class ProjectWorksReportViewSet(ProjectReportViewSet):
    """Project Works."""

    report_class = ProjectWorksReport
    permission_feature = 'project-works'
