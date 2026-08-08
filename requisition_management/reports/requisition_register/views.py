from ..base.views import RequisitionReportViewSet
from .utils import RequisitionRegisterReport


class RequisitionRegisterReportViewSet(RequisitionReportViewSet):
    """A1 — Requisition Register (flagship)."""

    report_class = RequisitionRegisterReport
