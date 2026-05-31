import logging
from django.db import transaction
from django.db.models import Max

from rest_framework.response import Response
from rest_framework import status as STATUS

from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.models import EmployeeModelSnapshot
from authentication.user_handler import UserHandler
from audit.mixins import AuditLogMixin

from procurement.quotation.models import RequestForQuotation, RFQLineItem, RFQStatus

logger = logging.getLogger(__name__)


class RFQLineItemUtils:
    """Business logic for RFQLineItem CRUD within a DRAFT RFQ."""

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

    def _get_rfq(self, rfq_id):
        try:
            return RequestForQuotation.objects.get(pk=rfq_id), None
        except RequestForQuotation.DoesNotExist:
            return None, 'RFQ not found.'

    def _get_line_item(self, pk):
        try:
            return RFQLineItem.objects.select_related(
                'rfq', 'tagged_requisition_line', 'tagged_po_line'
            ).get(pk=pk), None
        except RFQLineItem.DoesNotExist:
            return None, 'RFQ Line Item not found.'

    def _next_line_no(self, rfq):
        result = RFQLineItem.objects.filter(rfq=rfq).aggregate(max_line=Max('line_no'))
        return (result['max_line'] or 0) + 1

    # â”€â”€ Fetch â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def fetch_line_items(self, rfq_id):
        """Return all line items for an RFQ."""
        rfq, error = self._get_rfq(rfq_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

        qs = RFQLineItem.objects.filter(rfq=rfq).select_related(
            'tagged_requisition_line__requisition_item',
            'tagged_po_line__item',
        ).order_by('line_no')

        from procurement.rfq.serializers.rfq_line_item_serializers import RFQLineItemSerializer
        serializer = RFQLineItemSerializer(qs, many=True)
        return Response({
            'message': 'RFQ line items fetched successfully.',
            'data': serializer.data,
        }, status=STATUS.HTTP_200_OK)

    # â”€â”€ Create â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @transaction.atomic
    def create_line_item(self, rfq_id, payload):
        """Add a new line item to a DRAFT RFQ."""
        rfq, error = self._get_rfq(rfq_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

        if rfq.status != RFQStatus.DRAFT:
            return Response({
                'error': f'Line items can only be added to DRAFT RFQs. Current status: {rfq.get_status_display()}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        tagged_req_line_id = payload.get('tagged_requisition_line_id')
        tagged_po_line_id = payload.get('tagged_po_line_id')
        quantity = payload.get('quantity')
        description = payload.get('description', '')

        if not quantity:
            return Response({'error': 'quantity is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        # Check for duplicate source line in this RFQ
        if tagged_req_line_id:
            if RFQLineItem.objects.filter(rfq=rfq, tagged_requisition_line_id=tagged_req_line_id).exists():
                return Response({
                    'error': 'This requisition line is already added to the RFQ.'
                }, status=STATUS.HTTP_400_BAD_REQUEST)
        elif tagged_po_line_id:
            if RFQLineItem.objects.filter(rfq=rfq, tagged_po_line_id=tagged_po_line_id).exists():
                return Response({
                    'error': 'This PO line is already added to the RFQ.'
                }, status=STATUS.HTTP_400_BAD_REQUEST)
        else:
            return Response({
                'error': 'Either tagged_requisition_line_id or tagged_po_line_id is required.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            # Lock RFQ row to prevent race on line_no
            rfq = RequestForQuotation.objects.select_for_update().get(pk=rfq.pk)
            line_no = self._next_line_no(rfq)

            line_item = RFQLineItem(
                rfq=rfq,
                line_no=line_no,
                quantity=quantity,
                description=description,
            )
            if tagged_req_line_id:
                line_item.tagged_requisition_line_id = tagged_req_line_id
            elif tagged_po_line_id:
                line_item.tagged_po_line_id = tagged_po_line_id

            line_item.save()  # full_clean() called inside save()

            AuditLogMixin().log_action(
                request=self.request,
                action='CREATE',
                instance=line_item,
                changes={'line_no': line_no, 'rfq': rfq.rfq_no},
            )

            from procurement.rfq.serializers.rfq_line_item_serializers import RFQLineItemSerializer
            return Response({
                'message': f'Line item {line_no} added to RFQ {rfq.rfq_no}.',
                'data': RFQLineItemSerializer(line_item).data,
            }, status=STATUS.HTTP_201_CREATED)

        except Exception as e:
            logger.error('create_line_item failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # â”€â”€ Update â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @transaction.atomic
    def update_line_item(self, pk, payload):
        """Update quantity or description of an RFQ line item (DRAFT RFQ only)."""
        line_item, error = self._get_line_item(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

        if line_item.rfq.status != RFQStatus.DRAFT:
            return Response({
                'error': 'Line items can only be updated on DRAFT RFQs.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            old_data = {'quantity': str(line_item.quantity), 'description': line_item.description}

            if 'quantity' in payload:
                line_item.quantity = payload['quantity']
            if 'description' in payload:
                line_item.description = payload['description']

            line_item.save()

            AuditLogMixin().log_action(
                request=self.request,
                action='UPDATE',
                instance=line_item,
                changes={'before': old_data},
            )

            from procurement.rfq.serializers.rfq_line_item_serializers import RFQLineItemSerializer
            return Response({
                'message': f'RFQ line item {line_item.line_no} updated.',
                'data': RFQLineItemSerializer(line_item).data,
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('update_line_item failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # â”€â”€ Delete â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @transaction.atomic
    def delete_line_item(self, pk):
        """
        Remove an RFQ line item from a DRAFT RFQ.

        Blocks deletion if SupplierQuotationLineItems already reference this line.
        Line numbers are NOT resequenced after deletion (gaps preserved for audit integrity).
        """
        line_item, error = self._get_line_item(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

        if line_item.rfq.status != RFQStatus.DRAFT:
            return Response({
                'error': 'Line items can only be deleted from DRAFT RFQs.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        # Block if any supplier quotation lines reference this RFQ line
        if line_item.supplier_quotation_lines.exists():
            return Response({
                'error': (
                    f'RFQ line item {line_item.line_no} cannot be deleted because '
                    'one or more supplier quotation lines reference it. '
                    'Remove those first.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            rfq_no = line_item.rfq.rfq_no
            line_no = line_item.line_no

            AuditLogMixin().log_action(
                request=self.request,
                action='DELETE',
                instance=line_item,
                changes={'line_no': line_no, 'rfq': rfq_no},
            )

            line_item.delete()

            return Response({
                'message': f'RFQ line item {line_no} removed from RFQ {rfq_no}.',
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('delete_line_item failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)



