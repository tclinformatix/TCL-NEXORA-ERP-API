from ..base import ProductionReportViewSet
from .utils import AbsorptionReport


class AbsorptionReportViewSet(ProductionReportViewSet):
    report_class = AbsorptionReport
