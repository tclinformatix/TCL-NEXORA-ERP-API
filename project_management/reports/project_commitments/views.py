from ..base.views import ProjectFinancialReportViewSet
from .utils import ProjectCommitmentsReport


class ProjectCommitmentsReportViewSet(ProjectFinancialReportViewSet):
    """B4 — Open Commitments (Encumbrance)."""

    report_class = ProjectCommitmentsReport
