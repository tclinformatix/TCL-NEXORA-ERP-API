from ..base.views import ProjectReportViewSet
from .utils import BudgetLineReport


class BudgetLineReportViewSet(ProjectReportViewSet):
    """Budget Management — Budget Items list."""

    report_class = BudgetLineReport
    permission_feature = 'budget-items'
