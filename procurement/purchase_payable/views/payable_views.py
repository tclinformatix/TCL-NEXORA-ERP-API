import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_any_permission
from requisition_management.pagination import CustomPageNumberPagination

from procurement.purchase_payable.models import PurchasePayableRecord
from procurement.purchase_payable.serializers.payable_serializers import (
    PurchasePayableListSerializer, PurchasePayableDetailSerializer,
)

logger = logging.getLogger(__name__)


# Receipt payables are read while billing, in procurement reports and by accounting setup.
PAYABLE_READERS = [('vendor-bill', 'view'), ('procurement-reports', 'view'), ('procurement-accounting-config', 'view')]


class PurchasePayableViewSet(viewsets.ViewSet):
    """
    Read-only view of system-created purchase payable records.

    Endpoints:
        GET /fetch/           – list payable records
        GET /{id}/detail/     – full detail with line items
    """

    pagination_class = CustomPageNumberPagination

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @require_any_permission(PAYABLE_READERS)
    @action(detail=False, methods=['GET'], url_path='fetch',
            permission_classes=[IsAuthenticated])
    def fetch_payables(self, request):
        """
        Query params: status, supplier, purchase_order, date_from, date_to
        """
        try:
            qs = PurchasePayableRecord.objects.select_related(
                'supplier', 'grn', 'purchase_order', 'currency',
            ).order_by('-created_at')

            if request.query_params.get('status'):
                qs = qs.filter(status=request.query_params['status'])
            if request.query_params.get('supplier'):
                qs = qs.filter(supplier_id=request.query_params['supplier'])
            if request.query_params.get('purchase_order'):
                qs = qs.filter(purchase_order_id=request.query_params['purchase_order'])
            if request.query_params.get('date_from'):
                qs = qs.filter(created_at__date__gte=request.query_params['date_from'])
            if request.query_params.get('date_to'):
                qs = qs.filter(created_at__date__lte=request.query_params['date_to'])

            page = self.paginator.paginate_queryset(qs, request)
            if page is not None:
                return self.paginator.get_paginated_response(
                    PurchasePayableListSerializer(page, many=True).data
                )
            return Response({'results': PurchasePayableListSerializer(qs, many=True).data})
        except Exception as e:
            logger.error('fetch_payables failed: %s', e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_any_permission(PAYABLE_READERS)
    @action(detail=True, methods=['GET'], url_path='detail',
            permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            payable = PurchasePayableRecord.objects.select_related(
                'supplier', 'grn', 'purchase_order', 'requisition',
                'ap_journal_entry', 'ap_account', 'currency', 'created_by',
            ).prefetch_related(
                'line_items__item', 'line_items__grn_line', 'line_items__po_line',
            ).get(pk=pk)
            return Response({'data': PurchasePayableDetailSerializer(payable).data})
        except PurchasePayableRecord.DoesNotExist:
            return Response({'error': 'Payable record not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('get_payable_detail pk=%s failed: %s', pk, e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


