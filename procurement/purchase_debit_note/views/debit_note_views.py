import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination

from procurement.purchase_debit_note.utils.debit_note_request_utils import DebitNoteRequestUtils
from procurement.purchase_debit_note.serializers.debit_note_serializers import (
    DebitNoteListSerializer, DebitNoteDetailSerializer,
)

logger = logging.getLogger(__name__)


class ProcurementDebitNoteViewSet(viewsets.ViewSet):
    """
    ViewSet for supplier Debit Notes (purchase returns from QC rejection).

    Endpoints (under /procurement/debit-note/):
        GET  /fetch/                 – list debit notes (filterable)
        GET  /{id}/detail/           – full debit note detail
        POST /{id}/submit-approval/  – DRAFT → PENDING_APPROVAL (signatory)
        POST /{id}/reject/           – reject debit note (pre-posting)
    """

    pagination_class = CustomPageNumberPagination

    @property
    def utils(self):
        return DebitNoteRequestUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @action(detail=False, methods=['GET'], url_path='fetch',
            permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            params = {k: v for k, v in {
                'status': request.query_params.get('status'),
                'grn': request.query_params.get('grn'),
                'supplier': request.query_params.get('supplier'),
                'reason_type': request.query_params.get('reason_type'),
            }.items() if v is not None}

            queryset = self.utils.fetch_debit_notes(params)
            page = self.paginator.paginate_queryset(queryset, request)
            if page is not None:
                return self.paginator.get_paginated_response(DebitNoteListSerializer(page, many=True).data)
            return Response({'results': DebitNoteListSerializer(queryset, many=True).data})
        except Exception as e:
            logger.error('debit note fetch failed: %s', e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=True, methods=['GET'], url_path='detail',
            permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        debit_note, error = self.utils.get_detail(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return Response({'data': DebitNoteDetailSerializer(debit_note).data})

    @action(detail=True, methods=['POST'], url_path='submit-approval',
            permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        debit_note, error = self.utils.get_detail(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.submit_for_approval(debit_note)

    @action(detail=True, methods=['POST'], url_path='reject',
            permission_classes=[IsAuthenticated])
    def reject(self, request, pk=None):
        debit_note, error = self.utils.get_detail(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.reject(debit_note, request.data)
