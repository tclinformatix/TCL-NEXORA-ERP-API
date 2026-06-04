import logging
from decimal import Decimal
from django.db import transaction
from django.db.models import Max

from rest_framework.response import Response
from rest_framework import status as STATUS

from system_manager.error_flattener import flatten_error
from snapshot.models import EmployeeModelSnapshot
from authentication.user_handler import UserHandler
from audit.mixins import AuditLogMixin

from procurement.purchase_order.models import (
    PurchaseOrder, PurchaseOrderLineItems, PurchaseOrderStatusChoices
)
from procurement.purchase_order.utils.purchase_order_utils import (
    recalculate_po_totals,
    _check_requisition_quantity_ceiling,
    _format_req_qty_violation,
)

logger = logging.getLogger(__name__)


class PurchaseOrderLineItemUtils:
    """Business logic for PurchaseOrderLineItems CRUD."""

    def __init__(self, request):
        self.request = request

    def _get_employee_snapshot(self):
        try:
            user_data = UserHandler(self.request).prepare_user_data(self.request.user)
            employee_id = user_data.get('user_id')
            if employee_id:
                return EmployeeModelSnapshot.objects.filter(
                    employee_id=employee_id
                ).order_by('-created_at').first()
        except Exception:
            pass
        return None

    def _get_po(self, po_id):
        try:
            return PurchaseOrder.objects.get(pk=po_id), None
        except PurchaseOrder.DoesNotExist:
            return None, 'Purchase Order not found.'

    def _get_line_item(self, pk):
        try:
            return PurchaseOrderLineItems.objects.select_related(
                'purchase_order', 'item', 'order_unit',
            ).get(pk=pk), None
        except PurchaseOrderLineItems.DoesNotExist:
            return None, 'Purchase Order Line Item not found.'

    def _next_line_no(self, po):
        result = PurchaseOrderLineItems.objects.filter(
            purchase_order=po
        ).aggregate(max_line=Max('line_no'))
        return (result['max_line'] or 0) + 1

    # ── Fetch ─────────────────────────────────────────────────────────────────

    def fetch_line_items(self, po_id):
        po, error = self._get_po(po_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

        qs = PurchaseOrderLineItems.objects.filter(
            purchase_order=po
        ).select_related(
            'item', 'order_unit', 'tagged_requisition_line',
            'source_comparison_award', 'created_by', 'last_updated_by',
        ).order_by('line_no')

        from procurement.purchase_order.serializers.purchase_order_line_item_serializers import (
            POLineItemSerializer
        )
        serializer = POLineItemSerializer(qs, many=True)
        return Response({
            'message': 'PO line items fetched.',
            'data': serializer.data,
        }, status=STATUS.HTTP_200_OK)

    # ── Create ────────────────────────────────────────────────────────────────

    @transaction.atomic
    def create_line_item(self, po_id, payload):
        """Add a line item to a DRAFT PO."""
        po, error = self._get_po(po_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

        if po.status != PurchaseOrderStatusChoices.DRAFT:
            return Response({
                'error': f'Line items can only be added to DRAFT purchase orders. Current status: {po.get_status_display()}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        item_id = payload.get('item_id')
        order_unit_id = payload.get('order_unit_id')
        ordered_quantity = payload.get('ordered_quantity')

        if not item_id or not order_unit_id:
            return Response(
                {'error': 'item_id and order_unit_id are required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        if ordered_quantity is None:
            return Response(
                {'error': 'ordered_quantity is required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        employee = self._get_employee_snapshot()
        try:
            po = PurchaseOrder.objects.select_for_update().get(pk=po.pk)
            line_no = self._next_line_no(po)

            line_item = PurchaseOrderLineItems(
                purchase_order=po,
                line_no=line_no,
                item_id=item_id,
                description=payload.get('description', ''),
                ordered_quantity=Decimal(str(ordered_quantity)),
                order_unit_id=order_unit_id,
                unit_price=Decimal(str(payload.get('unit_price', 0))),
                vat_tax_code_id=payload.get('vat_tax_code_id'),
                value_added_tax_percentage=Decimal(
                    str(payload.get('value_added_tax_percentage', 0))
                ),
                ait_tax_code_id=payload.get('ait_tax_code_id'),
                advance_income_tax_percentage=Decimal(
                    str(payload.get('advance_income_tax_percentage', 0))
                ),
                discount_amount=Decimal(str(payload.get('discount_amount', 0))),
                tagged_requisition_line_id=payload.get('tagged_requisition_line_id'),
                created_by=employee,
            )
            line_item.save()

            recalculate_po_totals(po)

            AuditLogMixin().log_action(
                request=self.request,
                action='CREATE',
                instance=line_item,
                changes={'line_no': line_no, 'po': po.po_no},
            )

            # Soft warning: inform caller if this line pushes committed qty over req ceiling
            warnings = []
            violations = _check_requisition_quantity_ceiling(po, include_self=False)
            if violations:
                warnings = [_format_req_qty_violation(v) for v in violations]

            from procurement.purchase_order.serializers.purchase_order_line_item_serializers import (
                POLineItemSerializer
            )
            response_body = {
                'message': f'Line item {line_no} added to PO {po.po_no}.',
                'data': POLineItemSerializer(line_item).data,
            }
            if warnings:
                response_body['warnings'] = warnings
            return Response(response_body, status=STATUS.HTTP_201_CREATED)

        except Exception as e:
            logger.error('create_line_item failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── Update ────────────────────────────────────────────────────────────────

    @transaction.atomic
    def update_line_item(self, pk, payload):
        """Update pricing / quantity (DRAFT PO only)."""
        line_item, error = self._get_line_item(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

        if line_item.purchase_order.status != PurchaseOrderStatusChoices.DRAFT:
            return Response({
                'error': 'Line items can only be updated on DRAFT purchase orders.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee_snapshot()
        try:
            updatable = [
                'description', 'ordered_quantity', 'unit_price',
                'value_added_tax_percentage', 'advance_income_tax_percentage',
                'discount_amount',
            ]
            old_data = {f: str(getattr(line_item, f, '')) for f in updatable}

            for field in updatable:
                if field in payload:
                    val = payload[field]
                    if field not in ('description',):
                        val = Decimal(str(val))
                    setattr(line_item, field, val)

            # Tax code FKs (master source of rate + GL routing)
            if 'vat_tax_code_id' in payload:
                line_item.vat_tax_code_id = payload['vat_tax_code_id']
            if 'ait_tax_code_id' in payload:
                line_item.ait_tax_code_id = payload['ait_tax_code_id']

            line_item.last_updated_by = employee
            line_item.save()

            recalculate_po_totals(line_item.purchase_order)

            AuditLogMixin().log_action(
                request=self.request,
                action='UPDATE',
                instance=line_item,
                changes={'before': old_data},
            )

            # Soft warning: inform caller if updated quantity pushes over req ceiling
            warnings = []
            violations = _check_requisition_quantity_ceiling(line_item.purchase_order, include_self=False)
            if violations:
                warnings = [_format_req_qty_violation(v) for v in violations]

            from procurement.purchase_order.serializers.purchase_order_line_item_serializers import (
                POLineItemSerializer
            )
            response_body = {
                'message': f'PO line item {line_item.line_no} updated.',
                'data': POLineItemSerializer(line_item).data,
            }
            if warnings:
                response_body['warnings'] = warnings
            return Response(response_body, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('update_line_item failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── Delete ────────────────────────────────────────────────────────────────

    @transaction.atomic
    def delete_line_item(self, pk):
        """Remove a line item from a DRAFT PO (triggers total recalculation)."""
        line_item, error = self._get_line_item(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

        if line_item.purchase_order.status != PurchaseOrderStatusChoices.DRAFT:
            return Response({
                'error': 'Line items can only be deleted from DRAFT purchase orders.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            po = line_item.purchase_order
            line_no = line_item.line_no
            po_no = po.po_no

            AuditLogMixin().log_action(
                request=self.request,
                action='DELETE',
                instance=line_item,
                changes={'line_no': line_no, 'po': po_no},
            )
            line_item.delete()
            recalculate_po_totals(po)

            return Response({
                'message': f'Line item {line_no} removed from PO {po_no}.',
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('delete_line_item failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)




