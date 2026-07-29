from ..base.views import InventoryReportViewSet
from .utils import GRNRegisterReport


class GRNRegisterReportViewSet(InventoryReportViewSet):
    """B5 — Goods Receipt Register (with landed cost)."""

    report_class = GRNRegisterReport
