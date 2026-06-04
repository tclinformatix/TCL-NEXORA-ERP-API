import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination

from procurement.purchase_order.models import PurchaseOrder
from procurement.purchase_order.utils.purchase_order_utils import PurchaseOrderUtils
from procurement.purchase_order.serializers.purchase_order_serializers import (
    POListSerializer, PODetailSerializer
)
from audit.utils import get_model_class_history
from django.db import DatabaseError
from system_manager.error_flattener import flatten_error

logger = logging.getLogger(__name__)


class PurchaseOrderViewSet(viewsets.ViewSet):
    """
    ViewSet for PurchaseOrder lifecycle management.

    Endpoints:
        GET    /fetch/                  – list with filters + pagination
        GET    /{id}/detail/            – full PO detail with line items
        POST   /create-direct/          – Flow 1: direct PO from RequisitionRaisedForPO
        PUT    /{id}/update/            – update DRAFT PO header
        POST   /{id}/submit/            – DRAFT → PENDING_APPROVAL
        POST   /{id}/approve/           – PENDING_APPROVAL → APPROVED
        POST   /{id}/reject/            – PENDING_APPROVAL → DRAFT
        POST   /{id}/assign-supplier/   – assign supplier to Flow-3 PO (no supplier yet)
        POST   /{id}/cancel/            – cancel PO
        GET    /{id}/status-history/    – CRUDLog + TransactionLog history
    """

    pagination_class = CustomPageNumberPagination

    @property
    def utils(self):
        return PurchaseOrderUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    def _get_po(self, pk):
        try:
            return PurchaseOrder.objects.select_related(
                'requisition', 'supplier', 'source_rfq',
                'purchase_currency', 'exchange_currency',
                'terms_and_conditions', 'purchaser',
                'created_by', 'last_updated_by', 'approved_by',
            ).prefetch_related('line_items').get(pk=pk), None
        except PurchaseOrder.DoesNotExist:
            return None, 'Purchase Order not found.'

    # ── List ──────────────────────────────────────────────────────────────────

    @action(detail=False, methods=['GET'], url_path='fetch',
            permission_classes=[IsAuthenticated])
    def fetch_pos(self, request):
        """
        List Purchase Orders.

        Query params:
            company_id    – User company id
            status        – DRAFT | PENDING_APPROVAL | APPROVED | etc.
            supplier      – UUID of Supplier
            rfq           – UUID of source RFQ
            raised_for_po – UUID of RequisitionRaisedForPO
            date_from / date_to – YYYY-MM-DD
        """
        try:
            params = {k: v for k, v in {
                'company_id':request.query_params.get('company_id'),
                'status': request.query_params.get('status'),
                'supplier': request.query_params.get('supplier'),
                'rfq': request.query_params.get('rfq'),
                'raised_for_po': request.query_params.get('raised_for_po'),
                'date_from': request.query_params.get('date_from'),
                'date_to': request.query_params.get('date_to'),
            }.items() if v is not None}

            queryset = self.utils.fetch_pos(params)
            page = self.paginator.paginate_queryset(queryset, request)
            if page is not None:
                serializer = POListSerializer(page, many=True)
                return self.paginator.get_paginated_response(serializer.data)

            serializer = POListSerializer(queryset, many=True)
            return Response({'results': serializer.data}, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('fetch_pos failed: %s', e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Detail ────────────────────────────────────────────────────────────────

    @action(detail=True, methods=['GET'], url_path='detail',
            permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        """Return full PO detail with line items and traceability."""
        po, error = self._get_po(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

        try:
            serializer = PODetailSerializer(po)
            return Response({'data': serializer.data}, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('PO detail pk=%s failed: %s', pk, e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Create Direct PO ──────────────────────────────────────────────────────

    @action(detail=False, methods=['POST'], url_path='create-direct',
            permission_classes=[IsAuthenticated])
    def create_direct(self, request):
        """
        Flow 1: Create a direct PO from a RequisitionRaisedForPO.

        Body:
            raised_for_po_id        (uuid, required)
            supplier_id             (uuid, required)
            purchase_currency_id    (uuid, required)
            exchange_currency_id    (uuid, required)
            exchange_rate           (decimal, default 1)
            expected_delivery_date  (YYYY-MM-DD, required)
            delivery_address        (string, required)
            terms_and_conditions_id (int|null)
            remarks                 (string, optional)
            line_items              (list, required — ≥1)
                item_id, order_unit_id, ordered_quantity, unit_price,
                [value_added_tax_percentage, advance_income_tax_percentage,
                 discount_amount, description, tagged_requisition_line_id]
        """
        return self.utils.create_direct_po(request.data)

    # ── Update ────────────────────────────────────────────────────────────────

    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update',
            permission_classes=[IsAuthenticated])
    def update_po(self, request, pk=None):
        """Update a DRAFT PO's header fields."""
        po, error = self._get_po(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.update_po(po, request.data)

    # ── Submit ────────────────────────────────────────────────────────────────

    @action(detail=True, methods=['POST'], url_path='submit',
            permission_classes=[IsAuthenticated])
    def submit(self, request, pk=None):
        """Transition DRAFT → PENDING_APPROVAL (requires supplier + ≥1 line item)."""
        po, error = self._get_po(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.submit_po(po)

    # ── Assign Supplier (Flow 3) ──────────────────────────────────────────────

    @action(detail=True, methods=['POST'], url_path='assign-supplier',
            permission_classes=[IsAuthenticated])
    def assign_supplier(self, request, pk=None):
        """
        Assign a supplier to a Flow-3 PO (PENDING_APPROVAL, no supplier, source_rfq set).
        Status stays PENDING_APPROVAL.

        Body:
            supplier_id  (uuid, required)
        """
        po, error = self._get_po(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.assign_supplier_to_po(po, request.data)

    # ── Cancel ────────────────────────────────────────────────────────────────

    @action(detail=True, methods=['POST'], url_path='cancel',
            permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        """Cancel a PO (blocked if in a received/billed/closed state or active CS)."""
        po, error = self._get_po(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.cancel_po(po)

    # ── Status History ────────────────────────────────────────────────────────

    @action(detail=True, methods=['GET'], url_path='status-history',
            permission_classes=[IsAuthenticated])
    def status_history(self, request, pk=None):
        """Return CRUDLog + TransactionLog history for this PO."""
        return self.utils.get_po_status_history(pk)
    
    @action(detail=True, methods=["GET"], url_path="get-po-history", permission_classes=[IsAuthenticated])
    def get_po_history(self, request, pk=None):
        try:
            audit_history = self.utils.get_po_history(pk)
            return Response(audit_history,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting PO history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching PO history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting PO history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=False,methods=['GET'],url_path='get-po-model-history', permission_classes=[IsAuthenticated])
    def get_po_model_history(self,request):
        try:
            po_model_history = get_model_class_history(PurchaseOrder)
            return Response(po_model_history,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get PO model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching PO model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get PO model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
