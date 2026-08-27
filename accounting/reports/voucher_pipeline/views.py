from ..base import AccountingReportViewSet
from .utils import VoucherPipelineReport


class VoucherPipelineReportViewSet(AccountingReportViewSet):
    report_class = VoucherPipelineReport
