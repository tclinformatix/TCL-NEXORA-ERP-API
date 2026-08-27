from ..base import AccountingReportViewSet
from .utils import GeneralLedgerReport


class GeneralLedgerReportViewSet(AccountingReportViewSet):
    report_class = GeneralLedgerReport
