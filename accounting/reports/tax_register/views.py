"""Two registers over the same body — see ``utils`` for why they share a module."""

from ..base import AccountingReportViewSet
from .utils import AITRegisterReport, VATRegisterReport


class VATRegisterReportViewSet(AccountingReportViewSet):
    report_class = VATRegisterReport


class AITRegisterReportViewSet(AccountingReportViewSet):
    report_class = AITRegisterReport
