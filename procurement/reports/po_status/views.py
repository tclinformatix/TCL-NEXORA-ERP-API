from ..base.views import ProcurementReportViewSet
from .utils import POStatusReport


class POStatusReportViewSet(ProcurementReportViewSet):
    """A1 — PO Status & Fulfilment."""

    report_class = POStatusReport
