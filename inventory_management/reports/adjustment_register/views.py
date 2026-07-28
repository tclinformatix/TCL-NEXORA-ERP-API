from ..base.views import InventoryReportViewSet
from .utils import AdjustmentRegisterReport


class AdjustmentRegisterReportViewSet(InventoryReportViewSet):
    """B7 — Stock Adjustment and Write-off."""

    report_class = AdjustmentRegisterReport
