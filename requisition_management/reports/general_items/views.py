from ..base.views import RequisitionReportViewSet
from .utils import GeneralItemsReport


class GeneralItemsReportViewSet(RequisitionReportViewSet):
    """C3 — General (Non-Budgeted) Items."""

    report_class = GeneralItemsReport
