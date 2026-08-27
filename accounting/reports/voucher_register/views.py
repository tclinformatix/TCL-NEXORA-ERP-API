from ..base import AccountingReportViewSet
from .utils import VoucherRegisterReport


class VoucherRegisterReportViewSet(AccountingReportViewSet):
    report_class = VoucherRegisterReport
