from ..base import AccountingReportViewSet
from .utils import TrialBalanceReport


class TrialBalanceReportViewSet(AccountingReportViewSet):
    report_class = TrialBalanceReport
