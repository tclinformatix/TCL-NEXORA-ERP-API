import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from permission_manager.decorators import require_hrm_permission

from system_manager.error_flattener import flatten_error
from requisition_management.pagination import CustomPageNumberPagination

from procurement.transaction_log.utils.transaction_log_utils import TransactionLogQueryUtils
from procurement.transaction_log.serializers.transaction_log_serializers import TransactionLogSerializer

logger = logging.getLogger(__name__)


class TransactionLogViewSet(viewsets.ViewSet):
    """
    Read-only ViewSet for ProcurementTransactionLog.

    Endpoints:
        GET  /fetch/                          â€” Paginated list with filters
        GET  /procurement-chain/{pk}/         â€” Full chain timeline for a RequisitionRaisedForPO
    """

    permission_classes = [IsAuthenticated]

    # List

    @require_hrm_permission('purchase-order', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch_logs(self, request):
        """
        List transaction log entries with optional filters.

        Query params:
            raised_for_po, rfq, supplier_quotation, comparison, purchase_order,
            transaction_type, date_from (YYYY-MM-DD), date_to (YYYY-MM-DD)
        """
        try:
            utils = TransactionLogQueryUtils(request)
            qs = utils.fetch_logs(request.query_params)

            paginator = CustomPageNumberPagination()
            paginated_qs = paginator.paginate_queryset(qs, request)
            serializer = TransactionLogSerializer(paginated_qs, many=True)

            return paginator.get_paginated_response(serializer.data)

        except Exception as e:
            logger.error('fetch_logs failed: %s', e, exc_info=True)
            return Response(
                {'error': flatten_error(e)},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # Procurement Chain Timeline

    @require_hrm_permission('purchase-order', 'view')
    @action(detail=True, methods=['GET'], url_path='procurement-chain')
    def get_procurement_chain(self, request, pk=None):
        """
        Return the full ordered event timeline for a RequisitionRaisedForPO chain.

        Includes all related RFQs, SupplierQuotations, Comparisons, and PurchaseOrders.
        Results are ordered by performed_at ascending (chronological).
        """
        try:
            utils = TransactionLogQueryUtils(request)
            chain_qs, error = utils.get_procurement_chain(pk)

            if error:
                return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

            serializer = TransactionLogSerializer(chain_qs, many=True)
            return Response({
                'message': 'Procurement chain fetched successfully.',
                'data': {
                    'raised_for_po_id': pk,
                    'total_events': chain_qs.count(),
                    'timeline': serializer.data,
                }
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('get_procurement_chain failed for pk=%s: %s', pk, e, exc_info=True)
            return Response(
                {'error': flatten_error(e)},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

