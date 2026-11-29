"""
WIP read + analytics ViewSet (Phase 11).

Relocated from ``inventory_management/work_in_progress`` into Planning & Forecasting.
Read-only subledger surfaces; the full construction WIP report is added in G2.

Endpoints (under /api/project-management/wip/):
    GET fetch-balances   – outstanding WIP balances (filter: company_id, project_code)
    GET fetch-ledger     – WIP entries (filter: company_id, project_code, status, direction, date_from/to)
    GET analytics        – chart-ready stats: summary + by_project / by_category / by_status / monthly_trend
"""

import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error
from system_manager.utils.pagination_utils import Pagination
from audit.utils import get_model_class_history

from .utils.wip_report_utils import WIPReportUtils
from .utils.wip_relief_utils import WIPReliefUtils
from ..models import WIPReliefDocument, WIPReliefLine
from ..serializers.wip_serializer import WIPEntrySerializer, WIPBalanceSerializer

logger = logging.getLogger(__name__)

FEATURE = 'wip'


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


class WIPViewSet(viewsets.ViewSet):
    """Read + analytics surface for Work In Progress."""

    FEATURE = FEATURE
    pagination_class = Pagination

    @property
    def report_utils(self):
        return WIPReportUtils(self.request)

    @property
    def relief_utils(self):
        return WIPReliefUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='wip-relief-utils', permission_classes=[IsAuthenticated])
    def utility_information_wip_relief(self, request):
        try:
            return Response(self.relief_utils.utils(), status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error('WIP relief utils failed to fetch', exc_info=True)
            return Response({'error': f'Error fetching WIP relief utils: {flatten_error(e)}'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
    
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='wip-report-utils', permission_classes=[IsAuthenticated])
    def utility_information_wip_report(self, request):
        try:
            return Response(self.report_utils.utils(), status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error('WIP report utils failed to fetch', exc_info=True)
            return Response({'error': f'Error fetching WIP report utils: {flatten_error(e)}'},
                            status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-balances', permission_classes=[IsAuthenticated])
    def fetch_balances(self, request):
        try:
            qs = self.report_utils.balances()
            page = self.paginator.paginate_queryset(qs, request)
            if page is not None:
                return Response(self.paginator.get_paginated_response(WIPBalanceSerializer(page, many=True).data),status=STATUS.HTTP_200_OK)
            return Response({'results': WIPBalanceSerializer(qs, many=True).data}, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('WIP balances fetch failed', exc_info=True)
            return Response({'error': f'Error fetching WIP balances: {flatten_error(e)}'},
                            status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-ledger', permission_classes=[IsAuthenticated])
    def fetch_ledger(self, request):
        try:
            qs = self.report_utils.ledger()
            page = self.paginator.paginate_queryset(qs, request)
            if page is not None:
                return Response(self.paginator.get_paginated_response(WIPEntrySerializer(page, many=True).data),status=STATUS.HTTP_200_OK)
            return Response({'results': WIPEntrySerializer(qs, many=True).data}, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('WIP ledger fetch failed', exc_info=True)
            return Response({'error': f'Error fetching WIP ledger: {flatten_error(e)}'},
                            status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='analytics', permission_classes=[IsAuthenticated])
    def analytics(self, request):
        try:
            return Response(self.report_utils.analytics(), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('WIP analytics failed', exc_info=True)
            return Response({'error': f'Error building WIP analytics: {flatten_error(e)}'},
                            status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='wip-report', permission_classes=[IsAuthenticated])
    def wip_report(self, request):
        """Full construction WIP report for a contract/project (filter: contract or project_code)."""
        try:
            return Response(self.report_utils.wip_report(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('WIP report failed', exc_info=True)
            return Response({'error': f'Error building WIP report: {flatten_error(e)}'},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── WIP relief documents (Dr COGS / Cr WIP) ────────────────────────────────

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-reliefs', permission_classes=[IsAuthenticated])
    def fetch_reliefs(self, request):
        try:
            return Response(self.relief_utils.fetch(),status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('WIP relief fetch failed', exc_info=True)
            return Response({'error': f'Unexpected error. {flatten_error(e)}'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-relief', permission_classes=[IsAuthenticated])
    def get_relief(self, request, pk=None):
        try:
            return Response(self.relief_utils.detail(pk), status=STATUS.HTTP_200_OK)
        except WIPReliefDocument.DoesNotExist:
            return Response({'error': f"WIP relief not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f'WIP relief detail failed {pk}', exc_info=True)
            return Response({'error': f'Unexpected error. {flatten_error(e)}'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-relief-lines', permission_classes=[IsAuthenticated])
    def get_relief_lines(self, request, pk=None):
        try:
            return Response(self.relief_utils.lines(pk), status=STATUS.HTTP_200_OK)
        except WIPReliefDocument.DoesNotExist:
            return Response({'error': f"WIP relief not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f'WIP relief lines fetch failed {pk}', exc_info=True)
            return Response({'error': f'Unexpected error. {flatten_error(e)}'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='get-relief-line', permission_classes=[IsAuthenticated])
    def get_relief_line(self, request, pk=None):
        try:
            return Response(self.relief_utils.get_line(pk), status=STATUS.HTTP_200_OK)
        except WIPReliefLine.DoesNotExist:
            return Response({'error': f"WIP relief line not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f'WIP relief line fetch failed {pk}', exc_info=True)
            return Response({'error': f'Unexpected error. {flatten_error(e)}'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=True, methods=['POST'], url_path='add-relief-line', permission_classes=[IsAuthenticated])
    def add_relief_line(self, request, pk=None):
        try:
            return Response(self.relief_utils.add_line(pk, request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except WIPReliefDocument.DoesNotExist:
            return Response({'error': f"WIP relief not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f'WIP relief line add failed {pk}', exc_info=True)
            return Response({'error': f'Unexpected error. {flatten_error(e)}'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PATCH'], url_path='update-relief-line', permission_classes=[IsAuthenticated])
    def update_relief_line(self, request, pk=None):
        try:
            return Response(self.relief_utils.update_line(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except WIPReliefLine.DoesNotExist:
            return Response({'error': f"WIP relief line not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f'WIP relief line update failed {pk}', exc_info=True)
            return Response({'error': f'Unexpected error. {flatten_error(e)}'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-relief-line', permission_classes=[IsAuthenticated])
    def delete_relief_line(self, request, pk=None):
        try:
            return Response(self.relief_utils.delete_line(pk), status=STATUS.HTTP_200_OK)
        except WIPReliefLine.DoesNotExist:
            return Response({'error': f"WIP relief line not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f'WIP relief line delete failed {pk}', exc_info=True)
            return Response({'error': f'Unexpected error. {flatten_error(e)}'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create-relief', permission_classes=[IsAuthenticated])
    def create_relief(self, request):
        try:
            return Response(self.relief_utils.create(request.data.copy()), status=STATUS.HTTP_201_CREATED)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('WIP relief create failed', exc_info=True)
            return Response({'error': f'Unexpected error. {flatten_error(e)}'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-relief', permission_classes=[IsAuthenticated])
    def update_relief(self, request, pk=None):
        try:
            return Response(self.relief_utils.update(pk, request.data.copy()), status=STATUS.HTTP_200_OK)
        except WIPReliefDocument.DoesNotExist:
            return Response({'error': f"WIP relief not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f'WIP relief update failed {pk}', exc_info=True)
            return Response({'error': f'Unexpected error. {flatten_error(e)}'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-relief', permission_classes=[IsAuthenticated])
    def delete_relief(self, request, pk=None):
        try:
            return Response(self.relief_utils.delete(pk), status=STATUS.HTTP_200_OK)
        except WIPReliefDocument.DoesNotExist:
            return Response({'error': f"WIP relief not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f'WIP relief delete failed {pk}', exc_info=True)
            return Response({'error': f'Unexpected error. {flatten_error(e)}'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=True, methods=['POST'], url_path='submit-relief', permission_classes=[IsAuthenticated])
    def submit_relief(self, request, pk=None):
        try:
            return Response(self.relief_utils.submit(pk), status=STATUS.HTTP_200_OK)
        except WIPReliefDocument.DoesNotExist:
            return Response({'error': f"WIP relief not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f'WIP relief submit failed {pk}', exc_info=True)
            return Response({'error': f'Unexpected error. {flatten_error(e)}'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=True, methods=['POST'], url_path='reverse-relief', permission_classes=[IsAuthenticated])
    def reverse_relief(self, request, pk=None):
        try:
            return Response(self.relief_utils.reverse(pk), status=STATUS.HTTP_200_OK)
        except WIPReliefDocument.DoesNotExist:
            return Response({'error': f"WIP relief not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _vmsg(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f'WIP relief reverse failed {pk}', exc_info=True)
            return Response({'error': f'Unexpected error. {flatten_error(e)}'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-relief-history', permission_classes=[IsAuthenticated])
    def get_relief_history(self, request, pk=None):
        try:
            return Response(self.relief_utils.get_history(pk), status=STATUS.HTTP_200_OK)
        except WIPReliefDocument.DoesNotExist:
            return Response({'error': f"WIP relief not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f'WIP relief history failed {pk}', exc_info=True)
            return Response({'error': f'Unexpected error. {flatten_error(e)}'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-relief-model-history', permission_classes=[IsAuthenticated])
    def get_relief_model_history(self, request):
        try:
            search = request.query_params.get('search')
            return Response(get_model_class_history(model_class=WIPReliefDocument, search=search,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('WIP relief model history failed', exc_info=True)
            return Response({'error': f'Unexpected error. {flatten_error(e)}'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-relief-line-history', permission_classes=[IsAuthenticated])
    def get_relief_line_history(self, request, pk=None):
        try:
            return Response(self.relief_utils.get_line_history(pk), status=STATUS.HTTP_200_OK)
        except WIPReliefLine.DoesNotExist:
            return Response({'error': f"WIP relief line not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f'WIP relief line history failed {pk}', exc_info=True)
            return Response({'error': f'Unexpected error. {flatten_error(e)}'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-relief-line-model-history', permission_classes=[IsAuthenticated])
    def get_relief_line_model_history(self, request):
        try:
            search = request.query_params.get('search')
            return Response(get_model_class_history(model_class=WIPReliefLine, search=search,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('WIP relief line model history failed', exc_info=True)
            return Response({'error': f'Unexpected error. {flatten_error(e)}'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
