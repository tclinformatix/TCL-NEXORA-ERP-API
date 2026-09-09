from ..base.views import ProjectAnalyticsReportViewSet
from .utils import ProjectEquipmentAssetReport


class ProjectEquipmentAssetReportViewSet(ProjectAnalyticsReportViewSet):
    """C5 — Equipment & Asset Utilisation."""

    report_class = ProjectEquipmentAssetReport
