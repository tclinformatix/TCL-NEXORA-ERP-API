from ..base import AccountingReportViewSet
from .utils import EquityChangesReport


class EquityChangesReportViewSet(AccountingReportViewSet):
    report_class = EquityChangesReport
