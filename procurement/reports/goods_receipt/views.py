from ..base.views import ProcurementReportViewSet
from .utils import GoodsReceiptReport


class GoodsReceiptReportViewSet(ProcurementReportViewSet):
    """C1 — Goods Receipt vs Purchase Order."""

    report_class = GoodsReceiptReport
