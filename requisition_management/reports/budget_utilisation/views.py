from ..base.views import RequisitionReportViewSet
from .utils import BudgetUtilisationReport


class BudgetUtilisationReportViewSet(RequisitionReportViewSet):
    """C1 — Budget vs Requisition (BOQ Utilisation)."""

    report_class = BudgetUtilisationReport
