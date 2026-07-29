from ..base.views import InventoryReportViewSet
from .utils import ReservedStockReport


class ReservedStockReportViewSet(InventoryReportViewSet):
    """C7 — Reserved / Committed Stock."""

    report_class = ReservedStockReport
