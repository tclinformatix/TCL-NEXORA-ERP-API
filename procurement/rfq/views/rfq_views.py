import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from requisition_management.pagination import CustomPageNumberPagination

from procurement.quotation.models import RequestForQuotation
from procurement.rfq.utils.rfq_utils import RFQUtils
from procurement.rfq.serializers.rfq_serializers import (
    RFQListSerializer, RFQDetailSerializer
)
from audit.utils import get_model_class_history
from django.db import DatabaseError
from system_manager.error_flattener import flatten_error

logger = logging.getLogger(__name__)


class RFQViewSet(viewsets.ViewSet):
    """
    ViewSet for Request For Quotation management.

    Endpoints:
        GET    /fetch/                    – list with filters + pagination
        GET    /{id}/detail/              – full RFQ detail (line items, suppliers, comparisons)
        POST   /raise-from-requisition/  – Flow 2: create RFQ from RequisitionRaisedForPO
        POST   /raise-from-po/           – Flow 3: create RFQ from a PENDING_APPROVAL PO
        POST   /{id}/publish/            – DRAFT → PUBLISHED
        POST   /{id}/cancel/             – cancel RFQ (reverts raised_for_po if applicable)
        PUT    /{id}/update/             – update DRAFT RFQ header / add suppliers
        GET    /{id}/status-history/     – CRUDLog + TransactionLog history
    """

    pagination_class = CustomPageNumberPagination

    @property
    def utils(self):
        return RFQUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    # ── List ──────────────────────────────────────────────────────────────────

    @require_hrm_permission('request-for-quotation', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch',permission_classes=[IsAuthenticated])
    def fetch_rfqs(self, request):
        """
        List RFQs with optional filters.

        Query params:
            status          – DRAFT | PUBLISHED | CANCELLED
            raised_for_po   – UUID of RequisitionRaisedForPO
            po              – UUID of PurchaseOrder
            date_from       – created_at >= YYYY-MM-DD
            date_to         – created_at <= YYYY-MM-DD
        """
        try:
            params = {k: v for k, v in {
                'company_id':request.query_params.get('company_id'),
                'status': request.query_params.get('status'),
                'raised_requisition_for_po': request.query_params.get('raised_requisition_for_po'),
                'po': request.query_params.get('po'),
                'date_from': request.query_params.get('date_from'),
                'date_to': request.query_params.get('date_to'),
                'search':request.query_params.get('search')
            }.items() if v is not None}

            queryset = self.utils.fetch_rfqs(params)
            page = self.paginator.paginate_queryset(queryset, request)
            if page is not None:
                serializer = RFQListSerializer(page, many=True)
                return self.paginator.get_paginated_response(serializer.data)

            serializer = RFQListSerializer(queryset, many=True)
            return Response({'results': serializer.data}, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('fetch_rfqs failed: %s', e, exc_info=True)
            return Response(
                {'error': f'Error fetching RFQs: {e}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    # ── Detail ────────────────────────────────────────────────────────────────

    @require_hrm_permission('request-for-quotation', 'view')
    @action(detail=True, methods=['GET'], url_path='detail',permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        """Return full RFQ detail including line items, suppliers, and comparison status."""
        try:
            rfq = RequestForQuotation.objects.select_related(
                'created_by', 'last_updated_by', 'raised_requisition_for_po', 'po',
                'terms_and_conditions',
            ).prefetch_related(
                'selected_suppliers',
                'rfq_line_items__tagged_requisition_line__requisition_item',
                'rfq_line_items__tagged_po_line__item',
                'supplier_quotations',
                'quotation_comparisons',
            ).get(pk=pk)

            serializer = RFQDetailSerializer(rfq)
            return Response({'data': serializer.data}, status=STATUS.HTTP_200_OK)

        except RequestForQuotation.DoesNotExist:
            return Response({'error': 'RFQ not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('get_detail RFQ pk=%s failed: %s', pk, e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Create (Flow 2) ───────────────────────────────────────────────────────

    @require_hrm_permission('request-for-quotation', 'create')
    @action(detail=False, methods=['POST'], url_path='raise-from-requisition',permission_classes=[IsAuthenticated])
    def raise_from_requisition(self, request):
        """
        Flow 2: Raise an RFQ from a RequisitionRaisedForPO.

        Body:
            raised_for_po_id         (uuid, required)
            selected_supplier_ids    (list[uuid], required — ≥1)
            deadline                 (YYYY-MM-DD, required)
            delivery_location        (string, required)
            notes                    (string, optional)
            item_required_delivery_date (YYYY-MM-DD, optional)
            terms_and_conditions_id  (int|null, optional)
            auto_populate_lines      (bool, default true)
        """
        return self.utils.raise_rfq_from_requisition(request.data)

    # ── Create (Flow 3) ───────────────────────────────────────────────────────

    @require_hrm_permission('request-for-quotation', 'create')
    @action(detail=False, methods=['POST'], url_path='raise-from-po',permission_classes=[IsAuthenticated])
    def raise_from_po(self, request):
        """
        Flow 3: Raise an RFQ from a PENDING_APPROVAL PurchaseOrder.

        Body:
            po_id                    (uuid, required)
            selected_supplier_ids    (list[uuid], required — ≥1)
            deadline                 (YYYY-MM-DD, required)
            delivery_location        (string, required)
            notes                    (string, optional)
            item_required_delivery_date (YYYY-MM-DD, optional)
            terms_and_conditions_id  (int|null, optional)
            auto_populate_lines      (bool, default true)
        """
        return self.utils.raise_rfq_from_po(request.data)

    # ── Publish ───────────────────────────────────────────────────────────────

    @require_hrm_permission('request-for-quotation', 'publish')
    @action(detail=True, methods=['POST'], url_path='publish',permission_classes=[IsAuthenticated])
    def publish(self, request, pk=None):
        """Transition DRAFT → PUBLISHED (requires ≥1 RFQ line item, ≥1 supplier, deadline ≥ today)."""
        try:
            rfq = RequestForQuotation.objects.select_related(
                'raised_requisition_for_po', 'po'
            ).prefetch_related(
                'selected_suppliers', 'rfq_line_items', 'supplier_quotations'
            ).get(pk=pk)
            return self.utils.publish_rfq(rfq)
        except RequestForQuotation.DoesNotExist:
            return Response({'error': 'RFQ not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    # ── Cancel ────────────────────────────────────────────────────────────────

    @require_hrm_permission('request-for-quotation', 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel',permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        """Cancel an RFQ. Reverts raised_for_po.status → PENDING if no other active RFQs remain."""
        try:
            rfq = RequestForQuotation.objects.select_related(
                'raised_requisition_for_po', 'po'
            ).prefetch_related('quotation_comparisons').get(pk=pk)
            return self.utils.cancel_rfq(rfq)
        except RequestForQuotation.DoesNotExist:
            return Response({'error': 'RFQ not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    # ── Update ────────────────────────────────────────────────────────────────

    @require_hrm_permission('request-for-quotation', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update',permission_classes=[IsAuthenticated])
    def update_rfq(self, request, pk=None):
        """
        Update a DRAFT RFQ's header fields.
        Adding new suppliers auto-creates SupplierQuotation records for them.

        Body (all optional):
            deadline, notes, delivery_location,
            item_required_delivery_date, terms_and_conditions_id,
            add_supplier_ids    (list[uuid]) — add new suppliers
            remove_supplier_ids (list[uuid]) — remove suppliers (only if no SQ exists yet)
        """
        try:
            rfq = RequestForQuotation.objects.prefetch_related(
                'selected_suppliers', 'supplier_quotations'
            ).get(pk=pk)
            return self.utils.update_rfq(rfq, request.data)
        except RequestForQuotation.DoesNotExist:
            return Response({'error': 'RFQ not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    # ── Status History ────────────────────────────────────────────────────────

    @require_hrm_permission('request-for-quotation', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='status-history',permission_classes=[IsAuthenticated])
    def status_history(self, request, pk=None):
        """Return CRUDLog + TransactionLog history for this RFQ."""
        return self.utils.get_rfq_status_history(pk)
    
    @require_hrm_permission('request-for-quotation', 'audit-view')
    @action(detail=True, methods=["GET"], url_path="get-rfq-history", permission_classes=[IsAuthenticated])
    def get_rfq_history(self, request, pk=None):
        try:
            audit_history = self.utils.get_rfq_history(pk)
            return Response(audit_history,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting RFQ history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching RFQ history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting RFQ history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('request-for-quotation', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-rfq-model-history', permission_classes=[IsAuthenticated])
    def get_rfq_model_history(self,request):
        try:
            rfq_model_history = get_model_class_history(model_class=RequestForQuotation,request=request)
            return Response(rfq_model_history,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get RFQ model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching RFQ model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get RFQ model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
