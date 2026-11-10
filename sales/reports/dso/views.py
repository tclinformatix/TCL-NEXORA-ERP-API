from ..base.views import SalesReportViewSet
from .utils import DSOReport


class DSOReportViewSet(SalesReportViewSet):
    """Days Sales Outstanding."""

    report_class = DSOReport
