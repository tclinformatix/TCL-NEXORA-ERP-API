from ..base.views import ProjectReportViewSet
from .utils import BOQHeaderReport


class BOQHeaderReportViewSet(ProjectReportViewSet):
    """BOQ Management — BOQ Headers list."""

    report_class = BOQHeaderReport
    permission_feature = 'boq-management'
