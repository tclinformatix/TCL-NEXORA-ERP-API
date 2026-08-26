from ..base import AccountingReportViewSet
from .utils import JournalLineRegisterReport


class JournalLineRegisterReportViewSet(AccountingReportViewSet):
    report_class = JournalLineRegisterReport
