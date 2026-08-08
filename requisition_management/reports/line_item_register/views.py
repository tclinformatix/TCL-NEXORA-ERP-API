from ..base.views import RequisitionReportViewSet
from .utils import LineItemRegisterReport


class LineItemRegisterReportViewSet(RequisitionReportViewSet):
    """A2 — Requisition Line Item Register."""

    report_class = LineItemRegisterReport
