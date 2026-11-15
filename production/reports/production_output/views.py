from ..base import ProductionReportViewSet
from .utils import ProductionOutputReport


class ProductionOutputReportViewSet(ProductionReportViewSet):
    report_class = ProductionOutputReport
