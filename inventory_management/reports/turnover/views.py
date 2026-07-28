from ..base.views import InventoryReportViewSet
from .utils import TurnoverReport


class TurnoverReportViewSet(InventoryReportViewSet):
    """D2 — Inventory Turnover & Days-on-Hand."""

    report_class = TurnoverReport
