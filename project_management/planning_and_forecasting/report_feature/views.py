"""
Phase 9 · Part 1 — Reporting thin ViewSets.

Each action parses the request, delegates to a ``*Utils`` method, and translates
exceptions to HTTP (mirrors ``dashboard_feature/views.py``). Feature slug
``pf-reports`` — ``view`` + domain ``generate``, ``manage-definitions`` (export /
schedule arrive in Parts 2-3).
"""

from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import ProtectedError
from django.http import HttpResponse

from system_manager.error_flattener import flatten_error
from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from audit.utils import get_model_class_history

from .utils import ReportUtils, ReportDefinitionUtils, ReportScheduleUtils
from ..models import ReportDefinition, ReportSnapshot, ReportSchedule

import logging
logger = logging.getLogger(__name__)

FEATURE = 'pf-reports'


def _vmsg(e):
    """
    Human-readable text for a validation error.

    Django's ValidationError carries `message_dict`/`messages`; DRF's carries
    `.detail` and neither of those, so this used to fall through to `str(e)` and
    put a raw repr in front of the user -- a create with a missing field showed
    "{'manager': [ErrorDetail(string='This field may not be null.', code='null')]}".
    `flatten_error` already understands both shapes.
    """
    return flatten_error(e)


class ReportViewSet(viewsets.ViewSet):
    """Discovery + execution + snapshot poll/history."""
    FEATURE = FEATURE

    @property
    def utils(self):
        return ReportUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='catalogue', permission_classes=[IsAuthenticated])
    def catalogue(self, request):
        """Permission-filtered report list: ``?category=&company_id=&search=``."""
        try:
            return Response(self.utils.catalogue(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching report catalogue. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='schema', permission_classes=[IsAuthenticated])
    def schema(self, request, pk=None):
        """Params schema for a report (``pk`` = report code)."""
        try:
            return Response(self.utils.schema(pk), status=STATUS.HTTP_200_OK)
        except ReportDefinition.DoesNotExist:
            return Response({'error': f"Report not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching report schema {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'generate')
    @action(detail=False, methods=['POST'], url_path='run', permission_classes=[IsAuthenticated])
    def run(self, request):
        """Run a report: body ``{code, params}`` → snapshot (sync ``done``, or ``queued`` → 202)."""
        try:
            data = self.utils.run(request.data.copy())
            code = STATUS.HTTP_202_ACCEPTED if data.get('status') == 'queued' else STATUS.HTTP_200_OK
            return Response(data, status=code)
        except ReportDefinition.DoesNotExist as e:
            return Response({'error': str(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except PermissionError as e:
            return Response({'error': str(e), 'code': 'PERMISSION_DENIED'}, status=STATUS.HTTP_403_FORBIDDEN)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error running report. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='snapshots', permission_classes=[IsAuthenticated])
    def fetch_snapshots(self, request):
        """Snapshot history: ``?code=&scope=&status=``."""
        try:
            return Response(self.utils.fetch_snapshots(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching report snapshots. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-snapshot', permission_classes=[IsAuthenticated])
    def get_snapshot(self, request, pk=None):
        """Poll a single snapshot by id (result_json + status)."""
        try:
            return Response(self.utils.get_snapshot(pk), status=STATUS.HTTP_200_OK)
        except ReportSnapshot.DoesNotExist:
            return Response({'error': f"Snapshot not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching snapshot {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'export')
    @action(detail=True, methods=['GET'], url_path='export', permission_classes=[IsAuthenticated])
    def export(self, request, pk=None):
        """Export a done snapshot: ``?export_format=json|csv|xlsx|pdf`` (NB: not ``format``)."""
        try:
            fmt = request.query_params.get('export_format') or request.query_params.get('fmt') or 'json'
            result = self.utils.export_snapshot(pk, fmt)
            if result['format'] == 'json':
                return Response(result['content'], status=STATUS.HTTP_200_OK)
            resp = HttpResponse(result['content'], content_type=result['content_type'])
            resp['Content-Disposition'] = f"attachment; filename=\"{result['filename']}\""
            return resp
        except ReportSnapshot.DoesNotExist:
            return Response({'error': f"Snapshot not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error exporting snapshot {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class ReportDefinitionViewSet(viewsets.ViewSet):
    """Report registry CRUD (manage-definitions)."""
    FEATURE = FEATURE

    @property
    def utils(self):
        return ReportDefinitionUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-definitions', permission_classes=[IsAuthenticated])
    def fetch_definitions(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching report definitions. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-definition', permission_classes=[IsAuthenticated])
    def get_definition(self, request, pk=None):
        try:
            return Response(self.utils.get(pk), status=STATUS.HTTP_200_OK)
        except ReportDefinition.DoesNotExist:
            return Response({'error': f"Report definition not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching report definition {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'manage-definitions')
    @action(detail=False, methods=['POST'], url_path='create-definition', permission_classes=[IsAuthenticated])
    def create_definition(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating report definition. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'manage-definitions')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-definition', permission_classes=[IsAuthenticated])
    def update_definition(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except ReportDefinition.DoesNotExist:
            return Response({'error': f"Report definition not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating report definition {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'manage-definitions')
    @action(detail=True, methods=['DELETE'], url_path='delete-definition', permission_classes=[IsAuthenticated])
    def delete_definition(self, request, pk=None):
        try:
            return Response(self.utils.delete(pk), status=STATUS.HTTP_200_OK)
        except ReportDefinition.DoesNotExist:
            return Response({'error': f"Report definition not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except ProtectedError:
            return Response({'error': "Cannot delete: snapshots reference this report. Deactivate it instead."},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error deleting report definition {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-definition-history', permission_classes=[IsAuthenticated])
    def get_definition_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except ReportDefinition.DoesNotExist:
            return Response({'error': f"Report definition not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching report definition history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-definition-model-history', permission_classes=[IsAuthenticated])
    def get_definition_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=ReportDefinition,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching report definition model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class ReportScheduleViewSet(viewsets.ViewSet):
    """Cron-driven recurring report delivery (schedule perm)."""
    FEATURE = FEATURE

    @property
    def utils(self):
        return ReportScheduleUtils(self.request)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-schedules', permission_classes=[IsAuthenticated])
    def fetch_schedules(self, request):
        try:
            return Response(self.utils.fetch(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching report schedules. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-schedule', permission_classes=[IsAuthenticated])
    def get_schedule(self, request, pk=None):
        try:
            return Response(self.utils.get(pk), status=STATUS.HTTP_200_OK)
        except ReportSchedule.DoesNotExist:
            return Response({'error': f"Report schedule not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching report schedule {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'schedule')
    @action(detail=False, methods=['POST'], url_path='create-schedule', permission_classes=[IsAuthenticated])
    def create_schedule(self, request):
        try:
            return Response(self.utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error creating report schedule. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'schedule')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-schedule', permission_classes=[IsAuthenticated])
    def update_schedule(self, request, pk=None):
        try:
            return Response(self.utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except ReportSchedule.DoesNotExist:
            return Response({'error': f"Report schedule not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error updating report schedule {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'schedule')
    @action(detail=True, methods=['DELETE'], url_path='delete-schedule', permission_classes=[IsAuthenticated])
    def delete_schedule(self, request, pk=None):
        try:
            return Response(self.utils.delete(pk), status=STATUS.HTTP_200_OK)
        except ReportSchedule.DoesNotExist:
            return Response({'error': f"Report schedule not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error deleting report schedule {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'schedule')
    @action(detail=True, methods=['POST'], url_path='run-now', permission_classes=[IsAuthenticated])
    def run_now(self, request, pk=None):
        try:
            return Response(self.utils.run_now(pk), status=STATUS.HTTP_202_ACCEPTED)
        except ReportSchedule.DoesNotExist:
            return Response({'error': f"Report schedule not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error triggering report schedule {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-schedule-history', permission_classes=[IsAuthenticated])
    def get_schedule_history(self, request, pk=None):
        try:
            return Response(self.utils.history(pk), status=STATUS.HTTP_200_OK)
        except ReportSchedule.DoesNotExist:
            return Response({'error': f"Report schedule not found: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching report schedule history {pk}. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-schedule-model-history', permission_classes=[IsAuthenticated])
    def get_schedule_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=ReportSchedule,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching report schedule model history. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"An unexpected error occurred. {flatten_error(e)}"}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
