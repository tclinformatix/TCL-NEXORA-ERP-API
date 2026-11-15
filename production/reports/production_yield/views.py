from ..base import ProductionReportViewSet
from .utils import YieldReport


class YieldReportViewSet(ProductionReportViewSet):
    report_class = YieldReport
