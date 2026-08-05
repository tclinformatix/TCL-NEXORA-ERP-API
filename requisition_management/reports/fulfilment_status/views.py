from ..base.views import RequisitionReportViewSet
from .utils import FulfilmentStatusReport


class FulfilmentStatusReportViewSet(RequisitionReportViewSet):
    """D1 — Requisition Fulfilment Status."""

    report_class = FulfilmentStatusReport
