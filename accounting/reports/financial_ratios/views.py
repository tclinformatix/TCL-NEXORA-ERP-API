from ..base import AccountingReportViewSet
from .utils import FinancialRatiosReport


class FinancialRatiosReportViewSet(AccountingReportViewSet):
    report_class = FinancialRatiosReport
