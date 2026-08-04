from ..base.views import InventoryReportViewSet
from .utils import ItemSubCategoryReport


class ItemSubCategoryReportViewSet(InventoryReportViewSet):
    """Masters — Item Sub-Categories."""

    report_class = ItemSubCategoryReport
