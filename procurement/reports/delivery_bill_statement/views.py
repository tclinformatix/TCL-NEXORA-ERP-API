from ..base.views import ProcurementReportViewSet
from .utils import DeliveryBillStatementReport


class DeliveryBillStatementReportViewSet(ProcurementReportViewSet):
    """B7 — Delivery-wise Bill Statement."""

    report_class = DeliveryBillStatementReport
