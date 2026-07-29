from ..base.views import InventoryReportViewSet
from .utils import StockCardReport


class StockCardReportViewSet(InventoryReportViewSet):
    """B3 — Item Stock Card (Bin Card)."""

    report_class = StockCardReport
