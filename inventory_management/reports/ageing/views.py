from ..base.views import InventoryReportViewSet
from .utils import StockAgeingReport


class StockAgeingReportViewSet(InventoryReportViewSet):
    """A3 — Stock Ageing."""

    report_class = StockAgeingReport
