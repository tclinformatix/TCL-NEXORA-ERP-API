from ..base import ProductionReportViewSet
from .utils import WorkCenterUtilisationReport


class WorkCenterUtilisationReportViewSet(ProductionReportViewSet):
    report_class = WorkCenterUtilisationReport
