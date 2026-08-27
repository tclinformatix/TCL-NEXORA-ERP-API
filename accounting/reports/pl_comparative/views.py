from ..base import AccountingReportViewSet
from .utils import ComparativeProfitLossReport


class ComparativeProfitLossReportViewSet(AccountingReportViewSet):
    report_class = ComparativeProfitLossReport
