from ..base import ProductionReportViewSet
from .utils import MaterialConsumptionReport


class MaterialConsumptionReportViewSet(ProductionReportViewSet):
    report_class = MaterialConsumptionReport
