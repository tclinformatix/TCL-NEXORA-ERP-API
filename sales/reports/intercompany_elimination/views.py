from ..base.views import SalesReportViewSet
from .utils import IntercompanyEliminationReport


class IntercompanyEliminationReportViewSet(SalesReportViewSet):
    """Inter-company Elimination."""

    report_class = IntercompanyEliminationReport
