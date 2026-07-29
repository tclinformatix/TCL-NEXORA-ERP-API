from ..base.views import InventoryReportViewSet
from .utils import BatchExpiryReport


class BatchExpiryReportViewSet(InventoryReportViewSet):
    """C5 — Batch Expiry & Traceability."""

    report_class = BatchExpiryReport
