from ..base.views import InventoryReportViewSet
from .utils import ItemCategoryReport


class ItemCategoryReportViewSet(InventoryReportViewSet):
    """Masters — Item Categories."""

    report_class = ItemCategoryReport
