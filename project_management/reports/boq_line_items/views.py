from ..base.views import ProjectReportViewSet
from .utils import BOQLineItemReport


class BOQLineItemReportViewSet(ProjectReportViewSet):
    """BOQ Management — BOQ Line Items list."""

    report_class = BOQLineItemReport
    permission_feature = 'boq-items'
