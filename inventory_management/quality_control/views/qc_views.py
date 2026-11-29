import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination

from inventory_management.quality_control.utils.qc_utils import QCUtils
from inventory_management.quality_control.serializers.qc_serializers import (
    QCListSerializer, QCDetailSerializer,
)
from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields
from django.db import DatabaseError
from system_manager.error_flattener import flatten_error
from ..models import QCInspection,QCInspectionLine
from permission_manager.decorators import require_hrm_permission

logger = logging.getLogger(__name__)


class QCInspectionViewSet(viewsets.ViewSet):
    """
    ViewSet for QC Inspection lifecycle management.

    Endpoints (under /inventory/quality-control/qc/):
        GET    /fetch/                       – list QC inspections (filterable)
        GET    /{id}/detail/                 – full QC inspection detail
        POST   /create-from-grn/             – create DRAFT QC from an APPROVED GRN
        POST   /{id}/record-result/          – record per-line accept/reject/disposition
        POST   /{id}/submit-approval/        – DRAFT → PENDING_APPROVAL (signatory)
        POST   /{id}/reject/                 – reject QC (pre-approval)
    """

    pagination_class = CustomPageNumberPagination

    @property
    def utils(self):
        return QCUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    def _get_qc(self, pk):
        qc, error = self.utils.get_detail(pk)
        return qc, error
    
    @require_hrm_permission('qc-inspection', 'view')
    @action(detail=False, methods=['GET'], url_path='utils',permission_classes=[IsAuthenticated])
    def utility_inmformation(self, request):
        try:
            data = self.utils._utility_information()
            return Response(data,status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception:
            raise

    # ── List ──────────────────────────────────────────────────────────────────

    @require_hrm_permission('qc-inspection', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch',permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            params = {k: v for k, v in {
                'company_id': request.query_params.get('company_id'),
                'status': request.query_params.get('status'),
                'grn': request.query_params.get('grn'),
                'date_from': request.query_params.get('date_from'),
                'date_to': request.query_params.get('date_to'),
                'search': request.query_params.get('search')
            }.items() if v is not None}

            queryset = self.utils.fetch_inspections(params)
            page = self.paginator.paginate_queryset(queryset, request)
            if page is not None:
                return self.paginator.get_paginated_response(QCListSerializer(page, many=True).data)
            return Response({'results': QCListSerializer(queryset, many=True).data})
        except Exception as e:
            logger.error('qc fetch failed: %s', e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Detail ────────────────────────────────────────────────────────────────

    @require_hrm_permission('qc-inspection', 'view')
    @action(detail=True, methods=['GET'], url_path='detail',permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        qc, error = self._get_qc(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return Response({'data': QCDetailSerializer(qc,context={'request':self.request}).data})

    # ── Create from GRN ───────────────────────────────────────────────────────
    @require_hrm_permission('qc-inspection', 'create')
    @action(detail=False, methods=['POST'], url_path='create-from-grn',permission_classes=[IsAuthenticated])
    def create_from_grn(self, request):
        return self.utils.create_from_grn(request.data)

    # ── Record inspection result ──────────────────────────────────────────────

    @require_hrm_permission('qc-inspection', 'update')
    @action(detail=True, methods=['POST'], url_path='record-result',permission_classes=[IsAuthenticated])
    def record_result(self, request, pk=None):
        qc, error = self._get_qc(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.record_inspection_result(qc, request.data)

    # ── Submit for approval ───────────────────────────────────────────────────

    @require_hrm_permission('qc-inspection', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-approval',permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        qc, error = self._get_qc(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.submit_for_approval(qc)

    # ── Reject ────────────────────────────────────────────────────────────────

    @require_hrm_permission('qc-inspection', 'protected')
    @action(detail=True, methods=['POST'], url_path='reject',permission_classes=[IsAuthenticated])
    def reject(self, request, pk=None):
        qc, error = self._get_qc(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.reject(qc, request.data)
    
    @require_hrm_permission('qc-inspection', 'audit-view')
    @action(detail=True, methods=["GET"], url_path="get-qc-history", permission_classes=[IsAuthenticated])
    def get_qc_history(self, request, pk=None):
        try:
            grn = QCInspection.objects.select_related(
               'company','grn','inspected_by','rejected_by'
            ).get(pk=pk)
            audit_history = get_object_audit_history(
                obj=grn,
                identifier_fields=build_identifier_fields(grn),
                label='Quality Control Inspection',
            )
            return Response(audit_history, status=STATUS.HTTP_200_OK)
        except QCInspection.DoesNotExist:
            return Response(
                {'error': f"QC Inspection not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching QC Inspection history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching QC Inspection history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching QC Inspection history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('qc-inspection', 'audit-view-model')
    @action(detail=False, methods=["GET"], url_path="get-qc-model-history", permission_classes=[IsAuthenticated])
    def get_qc_model_history(self, request):
        try:
            history = get_model_class_history(model_class=QCInspection,request=request)
            return Response(history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching QC Inspection model history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching QC Inspection model history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching QC Inspection model history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('qc-inspection', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-line-history', permission_classes=[IsAuthenticated])
    def get_line_history(self, request, pk=None):
        try:
            qc_line = QCInspectionLine.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=qc_line,
                identifier_fields=build_identifier_fields(qc_line),
                label='Quality Control Inspection Line',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except QCInspectionLine.DoesNotExist:
            return Response({'error': f'QC Inspection Line Item not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('QC Inspection Line Item history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('qc-inspection', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-line-model-history', permission_classes=[IsAuthenticated])
    def get_line_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=QCInspectionLine,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('QC Inspection Line Item model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
