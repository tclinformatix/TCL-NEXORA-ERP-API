from ..base.views import InventoryReportViewSet
from .utils import CountVarianceReport


class CountVarianceReportViewSet(InventoryReportViewSet):
    """C3 — Physical Count Variance."""

    report_class = CountVarianceReport
