from ..base.views import InventoryReportViewSet
from .utils import SerialRegisterReport


class SerialRegisterReportViewSet(InventoryReportViewSet):
    """C6 — Serial Number Register."""

    report_class = SerialRegisterReport
