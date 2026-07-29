from ..base.views import InventoryReportViewSet
from .utils import QCRegisterReport


class QCRegisterReportViewSet(InventoryReportViewSet):
    """C4 — QC Inspection & Rejection."""

    report_class = QCRegisterReport
