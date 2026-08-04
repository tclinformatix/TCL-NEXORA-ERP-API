from ..base.views import InventoryReportViewSet
from .utils import BinReport


class BinReportViewSet(InventoryReportViewSet):
    """Masters — Bin Locations."""

    report_class = BinReport
