from ..base.views import InventoryReportViewSet
from .utils import WarehouseDistributionReport


class WarehouseDistributionReportViewSet(InventoryReportViewSet):
    """A4 — Warehouse & Bin Stock Distribution."""

    report_class = WarehouseDistributionReport
