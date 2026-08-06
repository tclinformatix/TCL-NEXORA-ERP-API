from ..base.views import RequisitionReportViewSet
from .utils import OverdueReport


class OverdueReportViewSet(RequisitionReportViewSet):
    """B4 — Overdue & Pending Delivery."""

    report_class = OverdueReport
