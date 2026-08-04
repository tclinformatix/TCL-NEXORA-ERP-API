from ..base.views import InventoryReportViewSet
from .utils import ItemMasterReport


class ItemMasterReportViewSet(InventoryReportViewSet):
    """Masters — Item Catalogue."""

    report_class = ItemMasterReport
