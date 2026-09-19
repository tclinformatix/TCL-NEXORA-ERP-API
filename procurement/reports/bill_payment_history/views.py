from ..base.views import ProcurementReportViewSet
from .utils import BillPaymentHistoryReport


class BillPaymentHistoryReportViewSet(ProcurementReportViewSet):
    """B6 — Bill-wise Payment History."""

    report_class = BillPaymentHistoryReport
