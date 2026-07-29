from ..base.views import InventoryReportViewSet
from .utils import ReorderReport


class ReorderReportViewSet(InventoryReportViewSet):
    """C1 — Reorder / Below Minimum Stock."""

    report_class = ReorderReport
