"""
Shared ViewSet for inventory report exports.

Every report gets the same three endpoints with identical error handling and
permission gating, so a report's own ``views.py`` is three lines::

    class StockOnHandReportViewSet(InventoryReportViewSet):
        report_class = StockOnHandReport
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error

logger = logging.getLogger(__name__)

REPORT_FEATURE = 'inventory-reports'


class InventoryReportViewSet(viewsets.ViewSet):
    """PDF (inline, opens in a new tab), Excel (download) and JSON preview."""

    report_class = None

    @property
    def report(self):
        return self.report_class(self.request)

    @staticmethod
    def _params(request):
        return {key: value for key, value in request.query_params.items()}

    def _run(self, handler, request, label):
        try:
            return handler(self._params(request))
        except (ValidationError, DjangoValidationError) as e:
            message = flatten_error(e)
            logger.warning('Rejected %s: %s', label, message)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error('Error generating %s: %s', label, message, exc_info=True)
            return Response({'error': f'Error generating {label}. {message}'},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='preview', permission_classes=[IsAuthenticated])
    def preview(self, request):
        result = self._run(self.report.preview, request, 'report preview')
        if isinstance(result, Response):
            return result
        return Response(result, status=STATUS.HTTP_200_OK)

    @require_hrm_permission(REPORT_FEATURE, 'export')
    @action(detail=False, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def export_pdf(self, request):
        return self._run(self.report.generate_pdf, request, 'report pdf')

    @require_hrm_permission(REPORT_FEATURE, 'export')
    @action(detail=False, methods=['GET'], url_path='excel', permission_classes=[IsAuthenticated])
    def export_excel(self, request):
        return self._run(self.report.generate_excel, request, 'report excel')
