import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination

from procurement.quotation.models import SupplierQuotation
from procurement.rfq.utils.supplier_quotation_utils import SupplierQuotationUtils
from procurement.rfq.serializers.supplier_quotation_serializers import (
    SupplierQuotationListSerializer,
    SupplierQuotationDetailSerializer,
)

logger = logging.getLogger(__name__)


class SupplierQuotationViewSet(viewsets.ViewSet):
    """
    ViewSet for SupplierQuotation management.

    Endpoints:
        GET    /fetch/               – list with filters + pagination
        GET    /{id}/detail/         – full quotation detail with line items
        POST   /{id}/mark-viewed/    – PENDING → VIEWED
        POST   /{id}/submit/         – PENDING/VIEWED → SUBMITTED
        POST   /{id}/cancel/         – cancel (blocked if in active CS)
    """

    pagination_class = CustomPageNumberPagination

    @property
    def utils(self):
        return SupplierQuotationUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    # ── List ──────────────────────────────────────────────────────────────────

    @action(detail=False, methods=['GET'], url_path='fetch',
            permission_classes=[IsAuthenticated])
    def fetch_quotations(self, request):
        """
        List supplier quotations.

        Query params:
            rfq       – UUID of RFQ
            supplier  – UUID of Supplier
            status    – PENDING | VIEWED | SUBMITTED | CANCELLED
            date_from – YYYY-MM-DD
            date_to   – YYYY-MM-DD
        """
        try:
            params = {k: v for k, v in {
                'rfq': request.query_params.get('rfq'),
                'supplier': request.query_params.get('supplier'),
                'status': request.query_params.get('status'),
                'date_from': request.query_params.get('date_from'),
                'date_to': request.query_params.get('date_to'),
            }.items() if v is not None}

            queryset = self.utils.fetch_quotations(params)
            page = self.paginator.paginate_queryset(queryset, request)
            if page is not None:
                serializer = SupplierQuotationListSerializer(page, many=True)
                return self.paginator.get_paginated_response(serializer.data)

            serializer = SupplierQuotationListSerializer(queryset, many=True)
            return Response({'results': serializer.data}, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('fetch_quotations failed: %s', e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Detail ────────────────────────────────────────────────────────────────

    @action(detail=True, methods=['GET'], url_path='detail',
            permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        """Return full quotation detail with line items."""
        try:
            sq, error = self.utils.get_quotation_detail(pk)
            if error:
                return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

            serializer = SupplierQuotationDetailSerializer(sq)
            return Response({'data': serializer.data}, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('SQ detail pk=%s failed: %s', pk, e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Mark Viewed ───────────────────────────────────────────────────────────

    @action(detail=True, methods=['POST'], url_path='mark-viewed',
            permission_classes=[IsAuthenticated])
    def mark_viewed(self, request, pk=None):
        """Transition PENDING → VIEWED."""
        try:
            sq = SupplierQuotation.objects.select_related('rfq', 'supplier').get(pk=pk)
            return self.utils.mark_viewed(sq)
        except SupplierQuotation.DoesNotExist:
            return Response({'error': 'Supplier Quotation not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    # ── Submit ────────────────────────────────────────────────────────────────

    @action(detail=True, methods=['POST'], url_path='submit',
            permission_classes=[IsAuthenticated])
    def submit(self, request, pk=None):
        """
        Transition PENDING/VIEWED → SUBMITTED.
        Requires: RFQ=PUBLISHED, all RFQ line items covered by quotation lines.
        """
        try:
            sq = SupplierQuotation.objects.select_related(
                'rfq', 'supplier'
            ).prefetch_related(
                'line_items', 'rfq__rfq_line_items'
            ).get(pk=pk)
            return self.utils.submit_quotation(sq)
        except SupplierQuotation.DoesNotExist:
            return Response({'error': 'Supplier Quotation not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    # ── Cancel ────────────────────────────────────────────────────────────────

    @action(detail=True, methods=['POST'], url_path='cancel',
            permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        """Cancel a supplier quotation (blocked if included in active CS)."""
        try:
            sq = SupplierQuotation.objects.select_related('rfq', 'supplier').get(pk=pk)
            return self.utils.cancel_quotation(sq)
        except SupplierQuotation.DoesNotExist:
            return Response({'error': 'Supplier Quotation not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
