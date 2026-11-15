from ..base import ProductionReportViewSet
from .utils import CostPerUnitReport


class CostPerUnitReportViewSet(ProductionReportViewSet):
    report_class = CostPerUnitReport
