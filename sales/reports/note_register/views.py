from ..base.views import SalesReportViewSet
from .utils import NoteRegisterReport


class NoteRegisterReportViewSet(SalesReportViewSet):
    """Credit & Debit Note Register."""

    report_class = NoteRegisterReport
