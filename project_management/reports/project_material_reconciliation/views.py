from ..base.views import ProjectAnalyticsReportViewSet
from .utils import ProjectMaterialReconciliationReport


class ProjectMaterialReconciliationReportViewSet(ProjectAnalyticsReportViewSet):
    """C2 — Material Reconciliation & Wastage."""

    report_class = ProjectMaterialReconciliationReport
