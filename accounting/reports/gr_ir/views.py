from ..base import AccountingReportViewSet
from .utils import GRIRReport


class GRIRReportViewSet(AccountingReportViewSet):
    report_class = GRIRReport
