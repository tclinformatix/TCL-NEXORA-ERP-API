from ..base import AccountingReportViewSet
from .utils import IncomeStatementReport


class IncomeStatementReportViewSet(AccountingReportViewSet):
    report_class = IncomeStatementReport
