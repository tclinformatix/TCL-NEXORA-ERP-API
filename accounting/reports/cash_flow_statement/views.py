from ..base import AccountingReportViewSet
from .utils import CashFlowStatementReport


class CashFlowStatementReportViewSet(AccountingReportViewSet):
    report_class = CashFlowStatementReport
