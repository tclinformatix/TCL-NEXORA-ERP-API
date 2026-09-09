from ..base.views import ProjectFinancialReportViewSet
from .utils import ProjectRetentionAdvanceReport


class ProjectRetentionAdvanceReportViewSet(ProjectFinancialReportViewSet):
    """A7 — Retention & Advance Register."""

    report_class = ProjectRetentionAdvanceReport
