"""
Shared ViewSet plumbing for section-spec report exports.

Every report gets the same three endpoints with identical error handling:

    GET  <slug>/preview/   JSON sections for the on-screen hub
    GET  <slug>/pdf/       inline PDF (opens in a new browser tab)
    GET  <slug>/excel/     .xlsx download (live formulas + charts)

``@require_hrm_permission(feature, action)`` names its feature at class-body
evaluation time, so it cannot be inherited generically from one shared base
across two different features (``inventory-reports`` vs
``requisition-reports``). Each domain therefore defines its own thin
``<Domain>ReportViewSet`` whose three actions carry its own feature name and
call straight through to the ``do_*`` helpers below — see
``inventory_management.reports.base.views.InventoryReportViewSet`` for the
concrete pattern to copy.
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status as STATUS
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from system_manager.error_flattener import flatten_error

logger = logging.getLogger(__name__)


class SectionReportViewSetMixin:
    """Shared report/preview/pdf/excel plumbing — mix into a ``viewsets.ViewSet``."""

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

    def do_preview(self, request):
        result = self._run(self.report.preview, request, 'report preview')
        if isinstance(result, Response):
            return result
        return Response(result, status=STATUS.HTTP_200_OK)

    def do_export_pdf(self, request):
        return self._run(self.report.generate_pdf, request, 'report pdf')

    def do_export_excel(self, request):
        return self._run(self.report.generate_excel, request, 'report excel')
