from ..base.views import ProcurementReportViewSet
from .utils import RequisitionPipelineReport


class RequisitionPipelineReportViewSet(ProcurementReportViewSet):
    """A3 — Requisition -> PO Pipeline."""

    report_class = RequisitionPipelineReport
