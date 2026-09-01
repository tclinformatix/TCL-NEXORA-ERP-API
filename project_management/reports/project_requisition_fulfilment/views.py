from ..base.views import ProjectAnalyticsReportViewSet
from .utils import ProjectRequisitionFulfilmentReport


class ProjectRequisitionFulfilmentReportViewSet(ProjectAnalyticsReportViewSet):
    """C4 — Requisition to Fulfilment."""

    report_class = ProjectRequisitionFulfilmentReport
