import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated

from procurement.rfq.utils.supplier_quotation_line_item_utils import SupplierQuotationLineItemUtils

logger = logging.getLogger(__name__)


class SupplierQuotationLineItemViewSet(viewsets.ViewSet):
    """
    ViewSet for SupplierQuotationLineItems CRUD.

    Endpoints:
        GET    /fetch/?supplier_quotation={id}  – list items for a quotation
        POST   /create/                         – add line item to quotation
        PUT    /{id}/update/                    – update pricing (SQ not SUBMITTED/CANCELLED)
        DELETE /{id}/delete/                    – remove item (blocked if awarded in active CS)
    """

    @property
    def utils(self):
        return SupplierQuotationLineItemUtils(self.request)

    # ── List ──────────────────────────────────────────────────────────────────

    @action(detail=False, methods=['GET'], url_path='fetch',
            permission_classes=[IsAuthenticated])
    def fetch_line_items(self, request):
        """
        Fetch line items for a supplier quotation.

        Query params:
            supplier_quotation  (uuid, required)
        """
        sq_id = request.query_params.get('supplier_quotation')
        if not sq_id:
            return Response(
                {'error': 'supplier_quotation query parameter is required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        return self.utils.fetch_line_items(sq_id)

    # ── Create ────────────────────────────────────────────────────────────────

    @action(detail=False, methods=['POST'], url_path='create',
            permission_classes=[IsAuthenticated])
    def create_line_item(self, request):
        """
        Add a pricing line to a supplier quotation.

        Body:
            supplier_quotation_id           (uuid, required)
            rfq_line_item_id                (uuid, required)
            unit_price                      (decimal, required)
            value_added_tax_percentage      (decimal, default 0)
            advance_income_tax_percentage   (decimal, default 0)
            discount_amount                 (decimal, default 0)
            notes                           (string, optional)
        """
        sq_id = request.data.get('supplier_quotation_id')
        if not sq_id:
            return Response(
                {'error': 'supplier_quotation_id is required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        return self.utils.create_line_item(sq_id, request.data)

    # ── Update ────────────────────────────────────────────────────────────────

    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update',
            permission_classes=[IsAuthenticated])
    def update_line_item(self, request, pk=None):
        """
        Update pricing fields on a quotation line item.
        Blocked when SQ is SUBMITTED or CANCELLED.

        Body (all optional):
            unit_price
            value_added_tax_percentage
            advance_income_tax_percentage
            discount_amount
            notes
        """
        return self.utils.update_line_item(pk, request.data)

    # ── Delete ────────────────────────────────────────────────────────────────

    @action(detail=True, methods=['DELETE'], url_path='delete',
            permission_classes=[IsAuthenticated])
    def delete_line_item(self, request, pk=None):
        """Remove a quotation line item (blocked if awarded in an active CS)."""
        return self.utils.delete_line_item(pk)
