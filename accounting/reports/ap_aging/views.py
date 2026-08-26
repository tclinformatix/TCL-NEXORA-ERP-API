from ..base import AccountingReportViewSet
from .utils import APAgingReport


class APAgingReportViewSet(AccountingReportViewSet):
    report_class = APAgingReport
