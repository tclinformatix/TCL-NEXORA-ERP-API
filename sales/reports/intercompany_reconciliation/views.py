from ..base.views import SalesReportViewSet
from .utils import IntercompanyReconciliationReport


class IntercompanyReconciliationReportViewSet(SalesReportViewSet):
    """Inter-company Reconciliation."""

    report_class = IntercompanyReconciliationReport
