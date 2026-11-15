from ..base import ProductionReportViewSet
from .utils import ProductionOrderRegisterReport


class ProductionOrderRegisterReportViewSet(ProductionReportViewSet):
    report_class = ProductionOrderRegisterReport
