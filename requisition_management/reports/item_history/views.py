from ..base.views import RequisitionReportViewSet
from .utils import ItemHistoryReport


class ItemHistoryReportViewSet(RequisitionReportViewSet):
    """E4 — Item Requisition History."""

    report_class = ItemHistoryReport
