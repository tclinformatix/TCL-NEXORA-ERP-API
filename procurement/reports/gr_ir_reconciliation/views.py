from ..base.views import ProcurementReportViewSet
from .utils import GRIRReconciliationReport


class GRIRReconciliationReportViewSet(ProcurementReportViewSet):
    """B5 — GR-IR Reconciliation."""

    report_class = GRIRReconciliationReport
