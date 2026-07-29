from ..base.views import InventoryReportViewSet
from .utils import ValuationReport


class ValuationReportViewSet(InventoryReportViewSet):
    """A2 — Inventory Valuation."""

    report_class = ValuationReport
