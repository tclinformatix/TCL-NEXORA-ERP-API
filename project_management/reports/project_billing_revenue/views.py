from ..base.views import ProjectFinancialReportViewSet
from .utils import ProjectBillingRevenueReport


class ProjectBillingRevenueReportViewSet(ProjectFinancialReportViewSet):
    """A5 — Contract Billing & Revenue Recognition."""

    report_class = ProjectBillingRevenueReport
