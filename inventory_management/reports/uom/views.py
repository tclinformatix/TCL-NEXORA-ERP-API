from ..base.views import InventoryReportViewSet
from .utils import UOMReport


class UOMReportViewSet(InventoryReportViewSet):
    """Masters — Units of Measure."""

    report_class = UOMReport
