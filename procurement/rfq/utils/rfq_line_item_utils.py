import logging
from django.db import transaction, DatabaseError
from django.db.models import Max
from django.utils.timezone import localtime

from rest_framework.response import Response
from rest_framework import status as STATUS

from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.models import EmployeeModelSnapshot
from authentication.user_handler import UserHandler
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name, _format_change_display

from procurement.quotation.models import RequestForQuotation, RFQLineItem, RFQStatus

logger = logging.getLogger(__name__)


class RFQLineItemUtils:
    """Business logic for RFQLineItem CRUD within a DRAFT RFQ."""

    def __init__(self, request):
        self.request = request
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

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

    # ── Fetch ─────────────────────────────────────────────────────────────────────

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

    # ── Create ────────────────────────────────────────────────────────────────────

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

    # ── Update ────────────────────────────────────────────────────────────────────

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

    # ── Delete ────────────────────────────────────────────────────────────────────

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

    # ── History ───────────────────────────────────────────────────────────────────

    def get_rfq_line_item_history(self, pk):
        """Return CRUDLog history for a single RFQ line item."""
        try:
            line_item, error = self._get_line_item(pk)
            if error:
                return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

            history_queryset = CRUDLog.objects.for_object(line_item).order_by('-timestamp')

            if not history_queryset.exists():
                return Response({
                    'line_item_id': str(line_item.id),
                    'total_changes': 0,
                    'message': 'No history available for this RFQ line item.',
                    'history': [],
                }, status=STATUS.HTTP_200_OK)

            formatted_history = []
            for log_entry in history_queryset:
                entry = {
                    'id': str(log_entry.id),
                    'timestamp': localtime(log_entry.timestamp).isoformat(),
                    'action': log_entry.action,
                    'action_type': log_entry.get_action_display(),
                    'performed_by': log_entry.user_display_name,
                    'user_type': log_entry.get_user_type_display_verbose(),
                    'description': log_entry.operation or log_entry.get_action_display(),
                    'ip_address': log_entry.ip_address or 'Unknown',
                }

                changes_made = []
                if log_entry.changes:
                    for field_name, change_data in log_entry.changes.items():
                        if not isinstance(change_data, dict):
                            old_value = 'N/A'
                            new_value = str(change_data)
                        else:
                            old_value = change_data.get('old', 'N/A')
                            new_value = change_data.get('new', 'N/A')

                        changes_made.append({
                            'field': field_name,
                            'field_name': _format_field_name(field_name),
                            'old_value': str(old_value),
                            'new_value': str(new_value),
                            'display': _format_change_display(field_name, old_value, new_value),
                        })

                entry['changes_made'] = changes_made
                entry['changes_count'] = len(changes_made)

                if log_entry.action == 'CREATE':
                    entry['summary'] = 'RFQ line item created'
                elif log_entry.action == 'DELETE':
                    entry['summary'] = 'RFQ line item deleted'
                elif log_entry.action == 'UPDATE':
                    if changes_made:
                        changed_fields = [c['field'] for c in changes_made]
                        if len(changed_fields) == 1:
                            entry['summary'] = f'Updated {changed_fields[0]}'
                        else:
                            entry['summary'] = f'Updated {len(changed_fields)} fields: {", ".join(changed_fields)}'
                    else:
                        entry['summary'] = 'Updated (no changes recorded)'
                else:
                    entry['summary'] = log_entry.get_action_display()

                formatted_history.append(entry)

            creation_log = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()

            response_data = {
                'line_item_id': str(line_item.id),
                'line_no': line_item.line_no,
                'rfq_no': str(line_item.rfq.rfq_no),
                'quantity': str(line_item.quantity),
                'description': line_item.description,
                'total_changes': history_queryset.count(),
                'history': formatted_history,
            }

            if creation_log:
                response_data['created_at'] = localtime(creation_log.timestamp).isoformat()
                response_data['created_by'] = creation_log.user_display_name
                response_data['created_by_type'] = creation_log.get_user_type_display_verbose()
                response_data['created_by_ip'] = creation_log.ip_address or "Unknown"

            if last_modification:
                response_data['last_modified_at'] = localtime(last_modification.timestamp).isoformat()
                response_data['last_modified_by'] = last_modification.user_display_name
                response_data['last_modified_by_type'] = last_modification.get_user_type_display_verbose()
                response_data['last_modified_by_ip'] = last_modification.ip_address or "Unknown"

            logger.info('Retrieved %d history records for RFQ line item %s', len(formatted_history), pk)

            return Response(response_data, status=STATUS.HTTP_200_OK)

        except RFQLineItem.DoesNotExist:
            logger.warning('RFQ line item with ID %s does not exist.', pk)
            return Response({'error': f'RFQ line item with ID {pk} does not exist.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except DatabaseError as e:
            logger.error('Database error fetching RFQ line item history: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        except Exception as e:
            logger.error('Unexpected error fetching RFQ line item history: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

