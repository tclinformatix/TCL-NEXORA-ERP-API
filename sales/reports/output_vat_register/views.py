from ..base.views import SalesReportViewSet
from .utils import OutputVATRegisterReport


class OutputVATRegisterReportViewSet(SalesReportViewSet):
    """Output VAT Register (Mushak-6.2 sales book)."""

    report_class = OutputVATRegisterReport
