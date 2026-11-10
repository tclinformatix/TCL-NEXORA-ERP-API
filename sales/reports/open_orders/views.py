from ..base.views import SalesReportViewSet
from .utils import OpenOrdersReport


class OpenOrdersReportViewSet(SalesReportViewSet):
    """Open Orders & Backlog."""

    report_class = OpenOrdersReport
