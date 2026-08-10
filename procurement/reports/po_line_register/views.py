from ..base.views import ProcurementReportViewSet
from .utils import POLineRegisterReport


class POLineRegisterReportViewSet(ProcurementReportViewSet):
    """A2 — PO Line Item Register."""

    report_class = POLineRegisterReport
