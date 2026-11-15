"""
Shared ViewSet for production report exports — a report's own ``views.py`` is three lines::

    class YieldReportViewSet(ProductionReportViewSet):
        report_class = YieldReport
"""

from rest_framework import viewsets
from rest_framework.decorators import action

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from report_engine.views import SectionReportViewSetMixin

REPORT_FEATURE = 'production-reports'


class ProductionReportViewSet(SectionReportViewSetMixin, viewsets.ViewSet):
    """PDF (inline, opens in a new tab), Excel (download) and JSON preview."""

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='preview', permission_classes=[IsAuthenticated])
    def preview(self, request):
        return self.do_preview(request)

    @require_hrm_permission(REPORT_FEATURE, 'export')
    @action(detail=False, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def export_pdf(self, request):
        return self.do_export_pdf(request)

    @require_hrm_permission(REPORT_FEATURE, 'export')
    @action(detail=False, methods=['GET'], url_path='excel', permission_classes=[IsAuthenticated])
    def export_excel(self, request):
        return self.do_export_excel(request)
