import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from requisition_management.pagination import CustomPageNumberPagination

from procurement.purchase_order.models import PurchaseOrder
from procurement.purchase_order.utils.purchase_order_utils import PurchaseOrderUtils
from procurement.purchase_order.utils.po_analytics_utils import PurchaseOrderAnalyticsUtils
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
    def analytics(self):
        return PurchaseOrderAnalyticsUtils(self.request)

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
                'created_by', 'last_updated_by', 'approved_by', 'settlement_employee',
            ).prefetch_related(
                'line_items', 'line_items__challan__supplier', 'shop_bills__supplier',
            ).get(pk=pk), None
        except PurchaseOrder.DoesNotExist:
            return None, 'Purchase Order not found.'

    # ── List ──────────────────────────────────────────────────────────────────

    @require_hrm_permission('purchase-order', 'view')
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
                'search':request.query_params.get('search'),
                'po_creation_type':request.query_params.get('po_creation_type'),
                'settlement_mode': request.query_params.get('settlement_mode'),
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

    @require_hrm_permission('purchase-order', 'view')
    @action(detail=True, methods=['GET'], url_path='detail',
            permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        """Return full PO detail with line items and traceability."""
        po, error = self._get_po(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

        try:
            serializer = PODetailSerializer(po,context={'request':self.request})
            return Response({'data': serializer.data}, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('PO detail pk=%s failed: %s', pk, e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('purchase-order', 'view')
    @action(detail=True, methods=['GET'], url_path='material-issues',
            permission_classes=[IsAuthenticated])
    def material_issues(self, request, pk=None):
        """
        What has been consumed from stock received against this PO.

        Queried directly over the ORM and gated by `purchase-order` — a user who can see
        this PO does not additionally need `material-issue` grants to see its consumption.
        """
        from inventory_management.material_issue.utils.material_issue_consumption_query import (
            issues_for_purchase_order,
        )
        po, error = self._get_po(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            return Response({'data': issues_for_purchase_order(po)}, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('PO material-issues pk=%s failed: %s', pk, e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('purchase-order', 'view')
    @action(detail=True, methods=['GET'], url_path='stock-transfers',
            permission_classes=[IsAuthenticated])
    def stock_transfers(self, request, pk=None):
        """
        What has been transferred out of the stock received against this PO.

        Stock received on a PO leaves the warehouse either by consumption (material issue) or
        by inter-warehouse movement — this is the second half of that picture. Gated by
        `purchase-order` like the material-issues endpoint above, so no `stock-transfer`
        grants are needed.
        """
        from inventory_management.stock_transfer.utils.stock_transfer_movement_query import (
            transfers_for_purchase_order,
        )
        po, error = self._get_po(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            return Response({'data': transfers_for_purchase_order(po)}, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('PO stock-transfers pk=%s failed: %s', pk, e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Create PO ──────────────────────────────────────────────────────

    @require_hrm_permission('purchase-order', 'create')
    @action(detail=False, methods=['POST'], url_path='create',
            permission_classes=[IsAuthenticated])
    def create_po(self, request):
        return self.utils.create_po(request.data)

    # ── Update ────────────────────────────────────────────────────────────────

    @require_hrm_permission('purchase-order', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update',
            permission_classes=[IsAuthenticated])
    def update_po(self, request, pk=None):
        """Update a DRAFT PO's header fields."""
        po, error = self._get_po(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.update_po(po, request.data)

    # ── Submit ────────────────────────────────────────────────────────────────

    @require_hrm_permission('purchase-order', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit',
            permission_classes=[IsAuthenticated])
    def submit(self, request, pk=None):
        """Transition DRAFT → PENDING_APPROVAL (requires supplier + ≥1 line item)."""
        po, error = self._get_po(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.submit_po(po)

    # ── Assign Supplier (Flow 3) ──────────────────────────────────────────────

    @require_hrm_permission('purchase-order', 'update')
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

    # ── Shop bills (employee-settled purchases) ───────────────────────────────

    @require_hrm_permission('purchase-order', 'update')
    @action(detail=True, methods=['POST'], url_path='shop-bills/add',
            permission_classes=[IsAuthenticated])
    def add_shop_bill(self, request, pk=None):
        """Add one shop's bill to a DRAFT/REJECTED employee-settled purchase.

        Body: supplier_id (uuid, required), challan_no and/or invoice_no
        (one required), challan_date, remarks.
        """
        po, error = self._get_po(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.add_shop_bill(po, request.data)

    @require_hrm_permission('purchase-order', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='shop-bills/(?P<shop_bill_id>[^/.]+)/update',
            permission_classes=[IsAuthenticated])
    def update_shop_bill(self, request, pk=None, shop_bill_id=None):
        """Correct a shop bill's shop, challan/invoice number or date."""
        po, error = self._get_po(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.update_shop_bill(po, shop_bill_id, request.data)

    @require_hrm_permission('purchase-order', 'update')
    @action(detail=True, methods=['DELETE'], url_path='shop-bills/(?P<shop_bill_id>[^/.]+)/delete',
            permission_classes=[IsAuthenticated])
    def delete_shop_bill(self, request, pk=None, shop_bill_id=None):
        """Remove a shop bill that no item line points at."""
        po, error = self._get_po(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.delete_shop_bill(po, shop_bill_id)

    @require_hrm_permission('purchase-order', 'view')
    @action(detail=True, methods=['GET'], url_path='employee-settlement',
            permission_classes=[IsAuthenticated])
    def employee_settlement(self, request, pk=None):
        """Per-shop figures, receipt vouchers, payments and the buyer's balance."""
        po, error = self._get_po(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.get_employee_settlement(po)

    # ── Cancel ────────────────────────────────────────────────────────────────

    @require_hrm_permission('purchase-order', 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel',
            permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        """Cancel a PO (blocked if in a received/billed/closed state or active CS)."""
        po, error = self._get_po(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.cancel_po(po)

    # ── Budget comparison ─────────────────────────────────────────────────────

    @require_hrm_permission('purchase-order', 'view')
    @action(detail=True, methods=['GET'], url_path='budget-comparison',
            permission_classes=[IsAuthenticated])
    def budget_comparison(self, request, pk=None):
        """Planned BOQ rate vs actual purchase rate, per line.

        Lines with no budget baseline (direct POs, GENERAL_ITEMS requisition lines)
        come back with has_budget=false — that is a real answer, not an error.
        """
        try:
            return Response(self.analytics.budget_comparison(pk), status=STATUS.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error building PO budget comparison: {message}", exc_info=True)
            return Response(
                {'error': f"Error building budget comparison. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('purchase-order', 'view')
    @action(detail=True, methods=['GET'], url_path='accounting-summary',
            permission_classes=[IsAuthenticated])
    def accounting_summary(self, request, pk=None):
        """Related GRNs / Vendor Bills (+ their vouchers) and payment progress for this PO."""
        try:
            return Response(self.analytics.accounting_summary(pk), status=STATUS.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error building PO accounting summary: {message}", exc_info=True)
            return Response(
                {'error': f"Error building accounting summary. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # ── Status History ────────────────────────────────────────────────────────

    @require_hrm_permission('purchase-order', 'view')
    @action(detail=True, methods=['GET'], url_path='status-history',
            permission_classes=[IsAuthenticated])
    def status_history(self, request, pk=None):
        """Return CRUDLog + TransactionLog history for this PO."""
        return self.utils.get_po_status_history(pk)
    
    @require_hrm_permission('purchase-order', 'audit-view')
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
        
    @require_hrm_permission('purchase-order', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-po-model-history', permission_classes=[IsAuthenticated])
    def get_po_model_history(self,request):
        try:
            po_model_history = get_model_class_history(model_class=PurchaseOrder,request=request)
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
