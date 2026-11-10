from ..base.views import SalesReportViewSet
from .utils import QuotationConversionReport


class QuotationConversionReportViewSet(SalesReportViewSet):
    """Quotation Conversion."""

    report_class = QuotationConversionReport
