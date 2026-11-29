from system_manager.utils.metadata_builder import MetadataBuilder
import logging
from decimal import Decimal
from django.db import transaction, DatabaseError
from django.db.models import Max
from django.utils.timezone import localtime

from rest_framework.response import Response
from rest_framework import status as STATUS

from system_manager.error_flattener import flatten_error
from snapshot.models import EmployeeModelSnapshot
from authentication.user_handler import UserHandler
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name, _format_change_display

from procurement.quotation.models import (
    SupplierQuotation, SupplierQuotationLineItems, SupplierQuotationStatus, RFQLineItem
)
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.serializers  import CompanyModelSnapshotListSerializer
from ..serializers.rfq_line_item_serializers import RFQLineItemSerializer

logger = logging.getLogger(__name__)


class SupplierQuotationLineItemUtils:
    """Business logic for SupplierQuotationLineItems CRUD."""

    def __init__(self, request):
        self.request = request
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    def utility_information(self):
        """MetadataBuilder contract: ``?static=true`` /
        ``?rfq_lines=true&rfq_id=<id>&supplier_quotation_id=<id>`` (the quotation's lines, whole)."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_companies(self.user_companies)
        rfq_id = builder.param('rfq_id')
        supplier_quotation_id = builder.param('supplier_quotation_id')
        if builder.wants('rfq_lines') and rfq_id and supplier_quotation_id:
            builder.add_value('rfq_lines', self._get_rfq_specific_lines(builder.require_company(), rfq_id, supplier_quotation_id))
        return builder.build()

    def _get_rfq_specific_lines(self,company_id,rfq_id,supplier_quotation_id):
        try:
            rfqs = RFQLineItem.objects.filter(
                rfq__id=rfq_id,
                rfq__raised_requisition_for_po__requisition_no__project__project_type__company__id=company_id
            ).exclude(supplier_quotation_lines__supplier_quotation__id=supplier_quotation_id)
            return RFQLineItemSerializer(rfqs,many=True).data
        except Exception:
            raise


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

    # ── Fetch ─────────────────────────────────────────────────────────────────────

    def fetch_line_items(self, sq_id):
        sq = SupplierQuotation.objects.select_related('rfq').get(pk=sq_id)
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

    # ── Create ────────────────────────────────────────────────────────────────────

    @transaction.atomic
    def create_line_item(self, sq_id, payload):
        """
        Add a line item to a supplier quotation.

        The rfq_line_item_id is required and must belong to the SQ's RFQ.
        tagged_requisition_line / tagged_po_line are auto-derived from rfq_line_item.
        """
        sq = SupplierQuotation.objects.select_related('rfq').get(pk=sq_id)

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
                unit_price=Decimal(str(payload.get('unit_price', 0))),
                value_added_tax_percentage=Decimal(str(payload.get('value_added_tax_percentage', 0))),
                advance_income_tax_percentage=Decimal(str(payload.get('advance_income_tax_percentage', 0))),
                discount_amount=Decimal(str(payload.get('discount_amount', 0))),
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

    # ── Update ────────────────────────────────────────────────────────────────────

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

            decimal_fields = {'unit_price', 'value_added_tax_percentage',
                             'advance_income_tax_percentage', 'discount_amount'}
            for field in list(decimal_fields) + ['notes']:
                if field in payload:
                    val = Decimal(str(payload[field])) if field in decimal_fields else payload[field]
                    setattr(line_item, field, val)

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

    # ── Delete ────────────────────────────────────────────────────────────────────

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

    # ── History ───────────────────────────────────────────────────────────────────

    def get_line_item_history(self, pk):
        """Return CRUDLog audit history for a SupplierQuotationLineItem."""
        try:
            line_item, error = self._get_line_item(pk)
            if error:
                from django.core.exceptions import ValidationError
                raise ValidationError(error)

            history_queryset = CRUDLog.objects.for_object(line_item).order_by('-timestamp')

            if not history_queryset.exists():
                return {
                    "line_item_id": str(line_item.id),
                    "total_changes": 0,
                    "message": "No history available for this Supplier Quotation Line Item",
                    "history": []
                }

            formatted_history = []
            for log_entry in history_queryset:
                entry = {
                    "id": str(log_entry.id),
                    "timestamp": localtime(log_entry.timestamp).isoformat(),
                    "action": log_entry.action,
                    "action_type": log_entry.get_action_display(),
                    "performed_by": log_entry.user_display_name,
                    "user_type": log_entry.get_user_type_display_verbose(),
                    "description": log_entry.operation or f"{log_entry.get_action_display()}",
                    "ip_address": log_entry.ip_address or "Unknown",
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
                            "field": field_name,
                            "field_name": _format_field_name(field_name),
                            "old_value": str(old_value),
                            "new_value": str(new_value),
                            "display": _format_change_display(field_name, old_value, new_value)
                        })

                entry["changes_made"] = changes_made
                entry["changes_count"] = len(changes_made)

                if log_entry.action == 'CREATE':
                    entry["summary"] = "Line item created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Line item deleted"
                elif log_entry.action == 'UPDATE':
                    if changes_made:
                        changed_fields = [c['field'] for c in changes_made]
                        if len(changed_fields) == 1:
                            entry["summary"] = f"Updated {changed_fields[0]}"
                        else:
                            entry["summary"] = f"Updated {len(changed_fields)} fields: {', '.join(changed_fields)}"
                    else:
                        entry["summary"] = "Updated (no changes recorded)"
                else:
                    entry["summary"] = log_entry.get_action_display()

                formatted_history.append(entry)

            creation_log = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()

            sq = line_item.supplier_quotation
            response_data = {
                "line_item_id": str(line_item.id),
                "line_no": line_item.line_no,
                "quotation_no": sq.quotation_no,
                "rfq_no": sq.rfq.rfq_no,
                "supplier": sq.supplier.supplier_name,
                "rfq_line_item_no": line_item.rfq_line_item.line_no if line_item.rfq_line_item else None,
                "unit_price": str(line_item.unit_price),
                "line_total": str(line_item.line_total),
                "notes": line_item.notes,
                "total_changes": history_queryset.count(),
                "history": formatted_history,
            }

            if creation_log:
                response_data["created_at"] = localtime(creation_log.timestamp).isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
                response_data["created_by_ip"] = creation_log.ip_address or "Unknown"

            if last_modification:
                response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
                response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"

            logger.info(f"Retrieved {len(formatted_history)} history records for line item {line_item.id}")
            return response_data

        except SupplierQuotationLineItems.DoesNotExist:
            logger.warning(f"Supplier Quotation Line Item with ID {pk} does not exist.")
            from django.core.exceptions import ValidationError
            raise ValidationError(f"Supplier Quotation Line Item with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching line item history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching line item history: {str(e)}", exc_info=True)
            raise
