import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated

from procurement.rfq.utils.rfq_line_item_utils import RFQLineItemUtils

logger = logging.getLogger(__name__)


class RFQLineItemViewSet(viewsets.ViewSet):
    """
    ViewSet for RFQLineItem CRUD.

    Endpoints:
        GET    /fetch/?rfq={id}      – list line items for an RFQ
        POST   /create/              – add line item to a DRAFT RFQ
        PUT    /{id}/update/         – update quantity / description (DRAFT RFQ only)
        DELETE /{id}/delete/         – remove line item (DRAFT RFQ; blocks if SQ lines reference it)
    """

    @property
    def utils(self):
        return RFQLineItemUtils(self.request)

    # ── List ──────────────────────────────────────────────────────────────────

    @action(detail=False, methods=['GET'], url_path='fetch',
            permission_classes=[IsAuthenticated])
    def fetch_line_items(self, request):
        """
        Fetch RFQ line items.

        Query params:
            rfq  (uuid, required) — parent RFQ ID
        """
        rfq_id = request.query_params.get('rfq')
        if not rfq_id:
            return Response(
                {'error': 'rfq query parameter is required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        return self.utils.fetch_line_items(rfq_id)

    # ── Create ────────────────────────────────────────────────────────────────

    @action(detail=False, methods=['POST'], url_path='create',
            permission_classes=[IsAuthenticated])
    def create_line_item(self, request):
        """
        Add a line item to a DRAFT RFQ.

        Body:
            rfq_id                      (uuid, required)
            tagged_requisition_line_id  (uuid) — required if Flow 1/2
            tagged_po_line_id           (uuid) — required if Flow 3
            quantity                    (decimal, required)
            description                 (string, optional)
        """
        rfq_id = request.data.get('rfq_id')
        if not rfq_id:
            return Response(
                {'error': 'rfq_id is required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        return self.utils.create_line_item(rfq_id, request.data)

    # ── Update ────────────────────────────────────────────────────────────────

    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update',
            permission_classes=[IsAuthenticated])
    def update_line_item(self, request, pk=None):
        """
        Update quantity or description (DRAFT RFQ only).

        Body (all optional):
            quantity     (decimal)
            description  (string)
        """
        return self.utils.update_line_item(pk, request.data)

    # ── Delete ────────────────────────────────────────────────────────────────

    @action(detail=True, methods=['DELETE'], url_path='delete',
            permission_classes=[IsAuthenticated])
    def delete_line_item(self, request, pk=None):
        """Remove a line item from a DRAFT RFQ (blocked if SQ lines reference it)."""
        return self.utils.delete_line_item(pk)
