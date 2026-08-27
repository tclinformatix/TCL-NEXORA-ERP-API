from ..base import AccountingReportViewSet
from .utils import VoucherReversalReport


class VoucherReversalReportViewSet(AccountingReportViewSet):
    report_class = VoucherReversalReport
