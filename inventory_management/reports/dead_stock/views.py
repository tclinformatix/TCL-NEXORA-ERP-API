from ..base.views import InventoryReportViewSet
from .utils import DeadStockReport


class DeadStockReportViewSet(InventoryReportViewSet):
    """C2 — Slow-moving, Non-moving and Dead Stock."""

    report_class = DeadStockReport
