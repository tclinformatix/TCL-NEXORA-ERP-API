from ..base.views import SalesReportViewSet
from .utils import DeliveredNotInvoicedReport


class DeliveredNotInvoicedReportViewSet(SalesReportViewSet):
    """Delivered, Not Invoiced."""

    report_class = DeliveredNotInvoicedReport
