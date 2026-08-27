from ..base import AccountingReportViewSet
from .utils import VoucherSequenceAuditReport


class VoucherSequenceAuditReportViewSet(AccountingReportViewSet):
    report_class = VoucherSequenceAuditReport
