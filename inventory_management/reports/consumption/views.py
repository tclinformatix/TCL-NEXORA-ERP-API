from ..base.views import InventoryReportViewSet
from .utils import ConsumptionReport


class ConsumptionReportViewSet(InventoryReportViewSet):
    """B4 — Material Issue / Consumption."""

    report_class = ConsumptionReport
