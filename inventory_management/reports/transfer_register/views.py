from ..base.views import InventoryReportViewSet
from .utils import TransferRegisterReport


class TransferRegisterReportViewSet(InventoryReportViewSet):
    """B6 — Stock Transfer Register."""

    report_class = TransferRegisterReport
