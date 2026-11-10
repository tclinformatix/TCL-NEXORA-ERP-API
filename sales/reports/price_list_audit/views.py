from ..base.views import SalesReportViewSet
from .utils import PriceListAuditReport


class PriceListAuditReportViewSet(SalesReportViewSet):
    """Price List Audit."""

    report_class = PriceListAuditReport
