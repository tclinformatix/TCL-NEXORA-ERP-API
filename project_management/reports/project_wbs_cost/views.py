from ..base.views import ProjectFinancialReportViewSet
from .utils import ProjectWBSCostReport


class ProjectWBSCostReportViewSet(ProjectFinancialReportViewSet):
    """D1 — WBS Cost Rollup."""

    report_class = ProjectWBSCostReport
