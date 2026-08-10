from ..base.views import ProcurementReportViewSet
from .utils import OpenDeliveriesReport


class OpenDeliveriesReportViewSet(ProcurementReportViewSet):
    """C3 — Open Deliveries & Delivery Forecast."""

    report_class = OpenDeliveriesReport
