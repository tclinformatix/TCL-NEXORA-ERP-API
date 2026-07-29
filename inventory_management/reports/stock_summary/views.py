from ..base.views import InventoryReportViewSet
from .utils import StockSummaryReport


class StockSummaryReportViewSet(InventoryReportViewSet):
    """B1 — Stock Summary (Opening to Closing)."""

    report_class = StockSummaryReport
