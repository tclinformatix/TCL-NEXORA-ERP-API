import logging
from django.db import transaction
from django.db.models import Max

from rest_framework.response import Response
from rest_framework import status as STATUS

from system_manager.error_flattener import flatten_error
from snapshot.models import EmployeeModelSnapshot
from authentication.user_handler import UserHandler
from audit.mixins import AuditLogMixin

from procurement.quotation.models import (
    SupplierQuotation, SupplierQuotationLineItems, SupplierQuotationStatus, RFQLineItem
)

logger = logging.getLogger(__name__)


class SupplierQuotationLineItemUtils:
    """Business logic for SupplierQuotationLineItems CRUD."""

    def __init__(self, request):
        self.request = request

    def _get_employee_snapshot(self):
        try:
            user_data = UserHandler(self.request).prepare_user_data(self.request.user)
            employee_id = user_data.get('employee_id')
            if employee_id:
                return EmployeeModelSnapshot.objects.filter(
                    employee_id=employee_id
                ).order_by('-created_at').first()
        except Exception:
            pass
        return None

    def _get_quotation(self, sq_id):
        try:
            return SupplierQuotation.objects.select_related('rfq').get(pk=sq_id), None
        except SupplierQuotation.DoesNotExist:
            return None, 'Supplier Quotation not found.'

    def _get_line_item(self, pk):
        try:
            return SupplierQuotationLineItems.objects.select_related(
                'supplier_quotation', 'rfq_line_item'
            ).get(pk=pk), None
        except SupplierQuotationLineItems.DoesNotExist:
            return None, 'Supplier Quotation Line Item not found.'

    def _next_line_no(self, sq):
        result = SupplierQuotationLineItems.objects.filter(supplier_quotation=sq).aggregate(max_line=Max('line_no'))
        return (result['max_line'] or 0) + 1

    # â”€â”€ Fetch â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def fetch_line_items(self, sq_id):
        sq, error = self._get_quotation(sq_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

        qs = SupplierQuotationLineItems.objects.filter(supplier_quotation=sq).select_related(
            'rfq_line_item__tagged_requisition_line__requisition_item',
            'rfq_line_item__tagged_po_line__item',
        ).order_by('line_no')

        from procurement.rfq.serializers.supplier_quotation_line_item_serializers import SupplierQuotationLineItemSerializer
        serializer = SupplierQuotationLineItemSerializer(qs, many=True)
        return Response({
            'message': 'Supplier quotation line items fetched.',
            'data': serializer.data,
        }, status=STATUS.HTTP_200_OK)

    # â”€â”€ Create â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @transaction.atomic
    def create_line_item(self, sq_id, payload):
        """
        Add a line item to a supplier quotation.

        The rfq_line_item_id is required and must belong to the SQ's RFQ.
        tagged_requisition_line / tagged_po_line are auto-derived from rfq_line_item.
        """
        sq, error = self._get_quotation(sq_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

        if sq.quotation_status in (SupplierQuotationStatus.SUBMITTED, SupplierQuotationStatus.CANCELLED):
            return Response({
                'error': (
                    f'Line items cannot be added to a {sq.get_quotation_status_display()} quotation.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        rfq_line_item_id = payload.get('rfq_line_item_id')
        if not rfq_line_item_id:
            return Response({'error': 'rfq_line_item_id is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        # Validate rfq_line_item belongs to this SQ's RFQ
        try:
            rfq_line_item = RFQLineItem.objects.get(pk=rfq_line_item_id, rfq=sq.rfq)
        except RFQLineItem.DoesNotExist:
            return Response({
                'error': 'RFQ line item not found or does not belong to this RFQ.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        # Prevent duplicates (unique_together enforced by DB too)
        if SupplierQuotationLineItems.objects.filter(supplier_quotation=sq, rfq_line_item=rfq_line_item).exists():
            return Response({
                'error': f'A line item for RFQ line {rfq_line_item.line_no} already exists in this quotation.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            # Lock SQ row for line_no assignment
            sq = SupplierQuotation.objects.select_for_update().get(pk=sq.pk)
            line_no = self._next_line_no(sq)

            line_item = SupplierQuotationLineItems(
                supplier_quotation=sq,
                line_no=line_no,
                rfq_line_item=rfq_line_item,
                unit_price=payload.get('unit_price', 0),
                value_added_tax_percentage=payload.get('value_added_tax_percentage', 0),
                advance_income_tax_percentage=payload.get('advance_income_tax_percentage', 0),
                discount_amount=payload.get('discount_amount', 0),
                notes=payload.get('notes', ''),
            )
            # save() calls _derive_source_from_rfq_line(), _compute_line_amounts(), _recalculate_totals()
            line_item.save()

            AuditLogMixin().log_action(
                request=self.request,
                action='CREATE',
                instance=line_item,
                changes={'line_no': line_no, 'rfq_line_item': rfq_line_item.line_no},
            )

            from procurement.rfq.serializers.supplier_quotation_line_item_serializers import SupplierQuotationLineItemSerializer
            return Response({
                'message': f'Line item {line_no} added to quotation {sq.quotation_no}.',
                'data': SupplierQuotationLineItemSerializer(line_item).data,
            }, status=STATUS.HTTP_201_CREATED)

        except Exception as e:
            logger.error('create_line_item failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # â”€â”€ Update â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @transaction.atomic
    def update_line_item(self, pk, payload):
        """Update pricing fields of a quotation line item (not SUBMITTED/CANCELLED)."""
        line_item, error = self._get_line_item(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

        sq = line_item.supplier_quotation
        if sq.quotation_status in (SupplierQuotationStatus.SUBMITTED, SupplierQuotationStatus.CANCELLED):
            return Response({
                'error': f'Cannot update line items on a {sq.get_quotation_status_display()} quotation.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            old_data = {
                'unit_price': str(line_item.unit_price),
                'vat_pct': str(line_item.value_added_tax_percentage),
                'ait_pct': str(line_item.advance_income_tax_percentage),
                'discount': str(line_item.discount_amount),
            }

            for field in ('unit_price', 'value_added_tax_percentage',
                          'advance_income_tax_percentage', 'discount_amount', 'notes'):
                if field in payload:
                    setattr(line_item, field, payload[field])

            # save() recomputes amounts and recalculates SQ totals
            line_item.save()

            AuditLogMixin().log_action(
                request=self.request,
                action='UPDATE',
                instance=line_item,
                changes={'before': old_data},
            )

            from procurement.rfq.serializers.supplier_quotation_line_item_serializers import SupplierQuotationLineItemSerializer
            return Response({
                'message': f'Quotation line item {line_item.line_no} updated.',
                'data': SupplierQuotationLineItemSerializer(line_item).data,
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('update_line_item failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # â”€â”€ Delete â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @transaction.atomic
    def delete_line_item(self, pk):
        """Remove a quotation line item (triggers SQ total recalculation)."""
        line_item, error = self._get_line_item(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

        sq = line_item.supplier_quotation
        if sq.quotation_status in (SupplierQuotationStatus.SUBMITTED, SupplierQuotationStatus.CANCELLED):
            return Response({
                'error': f'Cannot delete line items from a {sq.get_quotation_status_display()} quotation.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        # Block if this line is awarded in an active CS
        if line_item.awarded_in_comparisons.filter(
            comparison__comparison_status__in=('DRAFT', 'PENDING_APPROVAL')
        ).exists():
            return Response({
                'error': (
                    'Cannot delete this quotation line: it is referenced by an active '
                    'Comparative Statement award. Remove the award first.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            sq_no = sq.quotation_no
            line_no = line_item.line_no

            AuditLogMixin().log_action(
                request=self.request,
                action='DELETE',
                instance=line_item,
                changes={'line_no': line_no, 'quotation_no': sq_no},
            )

            # delete() triggers sq._recalculate_totals()
            line_item.delete()

            return Response({
                'message': f'Line item {line_no} removed from quotation {sq_no}.',
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)



