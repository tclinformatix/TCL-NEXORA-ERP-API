from ..base.views import ProjectReportViewSet
from .utils import BudgetHeaderReport


class BudgetHeaderReportViewSet(ProjectReportViewSet):
    """Budget Management — Budget Headers list."""

    report_class = BudgetHeaderReport
    permission_feature = 'budget-management'
