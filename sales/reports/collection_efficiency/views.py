from ..base.views import SalesReportViewSet
from .utils import CollectionEfficiencyReport


class CollectionEfficiencyReportViewSet(SalesReportViewSet):
    """Collection Effectiveness."""

    report_class = CollectionEfficiencyReport
