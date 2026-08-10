from ..base.views import ProcurementReportViewSet
from .utils import PriceVarianceReport


class PriceVarianceReportViewSet(ProcurementReportViewSet):
    """C4 — Purchase Price Variance (PPV)."""

    report_class = PriceVarianceReport
