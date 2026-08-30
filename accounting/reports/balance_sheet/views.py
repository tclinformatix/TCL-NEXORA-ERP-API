from ..base import AccountingReportViewSet
from .utils import BalanceSheetReport


class BalanceSheetReportViewSet(AccountingReportViewSet):
    report_class = BalanceSheetReport
