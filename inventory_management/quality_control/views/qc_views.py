import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination

from inventory_management.quality_control.utils.qc_utils import QCUtils
from inventory_management.quality_control.serializers.qc_serializers import (
    QCListSerializer, QCDetailSerializer,
)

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

    # ── List ──────────────────────────────────────────────────────────────────

    @action(detail=False, methods=['GET'], url_path='fetch',
            permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            params = {k: v for k, v in {
                'status': request.query_params.get('status'),
                'grn': request.query_params.get('grn'),
                'date_from': request.query_params.get('date_from'),
                'date_to': request.query_params.get('date_to'),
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

    @action(detail=True, methods=['GET'], url_path='detail',
            permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        qc, error = self._get_qc(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return Response({'data': QCDetailSerializer(qc).data})

    # ── Create from GRN ───────────────────────────────────────────────────────

    @action(detail=False, methods=['POST'], url_path='create-from-grn',
            permission_classes=[IsAuthenticated])
    def create_from_grn(self, request):
        return self.utils.create_from_grn(request.data)

    # ── Record inspection result ──────────────────────────────────────────────

    @action(detail=True, methods=['POST'], url_path='record-result',
            permission_classes=[IsAuthenticated])
    def record_result(self, request, pk=None):
        qc, error = self._get_qc(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.record_inspection_result(qc, request.data)

    # ── Submit for approval ───────────────────────────────────────────────────

    @action(detail=True, methods=['POST'], url_path='submit-approval',
            permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        qc, error = self._get_qc(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.submit_for_approval(qc)

    # ── Reject ────────────────────────────────────────────────────────────────

    @action(detail=True, methods=['POST'], url_path='reject',
            permission_classes=[IsAuthenticated])
    def reject(self, request, pk=None):
        qc, error = self._get_qc(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.reject(qc, request.data)
