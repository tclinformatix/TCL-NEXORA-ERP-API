from ..base.views import SalesReportViewSet
from .utils import ARAgeingReport


class ARAgeingReportViewSet(SalesReportViewSet):
    """AR Ageing."""

    report_class = ARAgeingReport
