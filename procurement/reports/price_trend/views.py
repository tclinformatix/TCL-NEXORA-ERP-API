from ..base.views import ProcurementReportViewSet
from .utils import PriceTrendReport


class PriceTrendReportViewSet(ProcurementReportViewSet):
    """D3 — Item Rate & Price Trend."""

    report_class = PriceTrendReport
