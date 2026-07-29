from ..base.views import InventoryReportViewSet
from .utils import LedgerRegisterReport


class LedgerRegisterReportViewSet(InventoryReportViewSet):
    """B2 — Stock Ledger / Movement Register."""

    report_class = LedgerRegisterReport
