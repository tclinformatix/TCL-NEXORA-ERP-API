from ..base.views import RequisitionReportViewSet
from .utils import OverBudgetReport


class OverBudgetReportViewSet(RequisitionReportViewSet):
    """C2 — Over-Budget Exception."""

    report_class = OverBudgetReport
