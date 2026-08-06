from ..base.views import InventoryReportViewSet
from .utils import WarehouseReport


class WarehouseReportViewSet(InventoryReportViewSet):
    """Masters — Warehouses."""

    report_class = WarehouseReport
