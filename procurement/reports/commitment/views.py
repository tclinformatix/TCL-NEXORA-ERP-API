from ..base.views import ProcurementReportViewSet
from .utils import CommitmentReport


class CommitmentReportViewSet(ProcurementReportViewSet):
    """A5 — Purchase Commitment."""

    report_class = CommitmentReport
