from ..base.views import ProcurementReportViewSet
from .utils import DeliveryChallanReport


class DeliveryChallanReportViewSet(ProcurementReportViewSet):
    """C2 — Delivery Challan List."""

    report_class = DeliveryChallanReport
