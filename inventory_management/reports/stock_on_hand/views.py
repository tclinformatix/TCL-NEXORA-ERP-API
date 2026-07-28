from ..base.views import InventoryReportViewSet
from .utils import StockOnHandReport


class StockOnHandReportViewSet(InventoryReportViewSet):
    """A1 — Stock on Hand (Stock Status)."""

    report_class = StockOnHandReport
