from ..base import ProductionReportViewSet
from .utils import WIPBalanceReport


class WIPBalanceReportViewSet(ProductionReportViewSet):
    report_class = WIPBalanceReport
