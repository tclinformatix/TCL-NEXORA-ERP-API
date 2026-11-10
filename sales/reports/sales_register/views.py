from ..base.views import SalesReportViewSet
from .utils import SalesRegisterReport


class SalesRegisterReportViewSet(SalesReportViewSet):
    """Sales Register."""

    report_class = SalesRegisterReport
