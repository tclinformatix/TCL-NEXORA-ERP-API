from ..base import ProductionReportViewSet
from .utils import PlantPnLReport


class PlantPnLReportViewSet(ProductionReportViewSet):
    report_class = PlantPnLReport
