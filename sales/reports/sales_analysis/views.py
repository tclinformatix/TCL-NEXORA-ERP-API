from ..base.views import SalesReportViewSet
from .utils import SalesAnalysisReport


class SalesAnalysisReportViewSet(SalesReportViewSet):
    """Sales Analysis by customer, item, salesperson, region."""

    report_class = SalesAnalysisReport
