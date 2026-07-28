from ..base.views import InventoryReportViewSet
from .utils import GLReconciliationReport


class GLReconciliationReportViewSet(InventoryReportViewSet):
    """D3 — Inventory GL Reconciliation (three-way tie-out)."""

    report_class = GLReconciliationReport
