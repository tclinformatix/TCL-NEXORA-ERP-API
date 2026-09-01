from ..base.views import ProjectAnalyticsReportViewSet
from .utils import ProjectMaterialConsumptionReport


class ProjectMaterialConsumptionReportViewSet(ProjectAnalyticsReportViewSet):
    """C1 — Material Consumption Register."""

    report_class = ProjectMaterialConsumptionReport
