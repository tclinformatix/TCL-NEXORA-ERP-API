import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission

from procurement.purchase_order.utils.purchase_order_line_item_utils import (
    PurchaseOrderLineItemUtils
)
from procurement.purchase_order.models import PurchaseOrderLineItems
from audit.utils import get_model_class_history
from django.db import DatabaseError
from system_manager.error_flattener import flatten_error

logger = logging.getLogger(__name__)


class PurchaseOrderLineItemViewSet(viewsets.ViewSet):
    """
    ViewSet for PurchaseOrderLineItems CRUD.

    Endpoints:
        GET    /fetch/?purchase_order={id}   – list line items for a PO
        POST   /create/                      – add line item to a DRAFT PO
        PUT    /{id}/update/                 – update pricing / quantity (DRAFT PO only)
        DELETE /{id}/delete/                 – remove (DRAFT PO; triggers recalculation)
    """

    @property
    def utils(self):
        return PurchaseOrderLineItemUtils(self.request)

    # ── List ──────────────────────────────────────────────────────────────────

    @require_hrm_permission('purchase-order-line-items', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch',
            permission_classes=[IsAuthenticated])
    def fetch_line_items(self, request):
        """
        Fetch line items for a purchase order.

        Query params:
            purchase_order  (uuid, required)
        """
        po_id = request.query_params.get('purchase_order')
        if not po_id:
            return Response(
                {'error': 'purchase_order query parameter is required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        return self.utils.fetch_line_items(po_id)

    # ── Create ────────────────────────────────────────────────────────────────

    @require_hrm_permission('purchase-order-line-items', 'create')
    @action(detail=False, methods=['POST'], url_path='create',
            permission_classes=[IsAuthenticated])
    def create_line_item(self, request):
        """
        Add a line item to a DRAFT PO.

        Body:
            purchase_order_id               (uuid, required)
            item_id                         (uuid, required)
            order_unit_id                   (uuid, required)
            ordered_quantity                (decimal, required)
            unit_price                      (decimal, required)
            description                     (string, optional)
            value_added_tax_percentage      (decimal, default 0)
            advance_income_tax_percentage   (decimal, default 0)
            discount_amount                 (decimal, default 0)
            tagged_requisition_line_id      (uuid, optional)
        """
        po_id = request.data.get('purchase_order_id')
        if not po_id:
            return Response(
                {'error': 'purchase_order_id is required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        return self.utils.create_line_item(po_id, request.data)

    @require_hrm_permission('purchase-order-line-items', 'create')
    @action(detail=False, methods=['POST'], url_path='bulk-create',permission_classes=[IsAuthenticated])
    def bulk_create_line_items(self, request):
        """
        Add multiple line items to a DRAFT PO in one request.

        Body:
            purchase_order_id   (uuid, required)
            line_items          (list, required) — each item:
                item_id                         (uuid, required)
                order_unit_id                   (uuid, required)
                ordered_quantity                (decimal, required)
                unit_price                      (decimal, default 0)
                description                     (string, optional)
                value_added_tax_percentage      (decimal, default 0)
                advance_income_tax_percentage   (decimal, default 0)
                discount_amount                 (decimal, default 0)
                tagged_requisition_line_id      (uuid, required for requisition-based POs)
        """
        po_id = request.data.get('purchase_order_id')
        if not po_id:
            return Response(
                {'error': 'purchase_order_id is required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        items = request.data.get('line_items')
        if not isinstance(items, list) or not items:
            return Response(
                {'error': 'line_items must be a non-empty list.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        return self.utils.bulk_create_line_items(po_id, items)

    # ── Update ────────────────────────────────────────────────────────────────

    @require_hrm_permission('purchase-order-line-items', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update',
            permission_classes=[IsAuthenticated])
    def update_line_item(self, request, pk=None):
        """
        Update a PO line item (DRAFT PO only).

        Body (all optional):
            item_id, order_unit_id   (Direct Purchase lines only)
            description
            ordered_quantity
            unit_price
            value_added_tax_percentage
            advance_income_tax_percentage
            discount_amount
        """
        return self.utils.update_line_item(pk, request.data)

    # ── Delete ────────────────────────────────────────────────────────────────

    @require_hrm_permission('purchase-order-line-items', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete',
            permission_classes=[IsAuthenticated])
    def delete_line_item(self, request, pk=None):
        """Remove a PO line item (DRAFT PO only; triggers PO total recalculation)."""
        return self.utils.delete_line_item(pk)


    @require_hrm_permission('purchase-order-line-items', 'audit-view')
    @action(detail=True, methods=["GET"], url_path="get-po-line-item-history", permission_classes=[IsAuthenticated])
    def get_po_line_item_history(self, request, pk=None):
        try:
            audit_history = self.utils.get_po_line_item_history(pk)
            return Response(audit_history,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting PO Line Item history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching PO Line Item history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting PO Line Item history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('purchase-order-line-items', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-po-line-item-model-history', permission_classes=[IsAuthenticated])
    def get_po_line_item_model_history(self,request):
        try:
            po_line_item_model_history = get_model_class_history(model_class=PurchaseOrderLineItems,request=request)
            return Response(po_line_item_model_history,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting PO Line Item model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching PO Line Item model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get PO Line Item model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )