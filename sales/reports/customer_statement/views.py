from ..base.views import SalesReportViewSet
from .utils import CustomerStatementReport


class CustomerStatementReportViewSet(SalesReportViewSet):
    """Customer Statement of Account."""

    report_class = CustomerStatementReport
