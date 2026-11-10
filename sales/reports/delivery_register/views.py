from ..base.views import SalesReportViewSet
from .utils import DeliveryRegisterReport


class DeliveryRegisterReportViewSet(SalesReportViewSet):
    """Delivery Register."""

    report_class = DeliveryRegisterReport
