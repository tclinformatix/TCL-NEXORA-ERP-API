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
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from audit.models import CRUDLog
from django.utils.timezone import localtime
from audit.utils import _format_field_name,_format_change_display
from django.core.exceptions import ValidationError
from django.db import DatabaseError
from procurement.purchase_order.utils.po_amount_rules import (
    LINE_AMOUNT_FIELDS, POAmountError, error_response_body, grand_total_error,
    item_cost_error, line_amount_errors, po_totals, raise_if, to_decimal,
)

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')


def _resolve_challan(po, payload, *, required, current=None):
    """Which shop bill does this line belong to?

    Returns `(challan_id, error)`. On an employee-settled purchase every line
    must name one of that purchase's own shop bills — a single-shop purchase is
    allowed to leave it out, since there is only one answer.
    """
    if not po.is_employee_settled:
        if payload.get('challan_id'):
            return None, 'Shop bills exist only on an employee-settled purchase.'
        return None, None

    if 'challan_id' in payload:
        challan_id = payload.get('challan_id') or None
    else:
        challan_id = current

    if challan_id is None and required:
        bills = list(po.shop_bills.values_list('id', flat=True))
        if len(bills) == 1:
            return bills[0], None
        return None, 'challan_id is required: name the shop bill this item was bought under.'

    if challan_id is not None and not po.shop_bills.filter(pk=challan_id).exists():
        return None, 'challan_id must name one of this purchase\'s shop bills.'
    return challan_id, None


def _line_amounts(data, label):
    """Parse a line payload's amount fields; absent ones default to zero (as before)."""
    return {
        'ordered_quantity': to_decimal(data.get('ordered_quantity'), f'{label}: ordered quantity', default=_ZERO),
        'unit_price': to_decimal(data.get('unit_price'), f'{label}: unit price', default=_ZERO),
        'value_added_tax_percentage': to_decimal(data.get('value_added_tax_percentage'), f'{label}: VAT %', default=_ZERO),
        'advance_income_tax_percentage': to_decimal(data.get('advance_income_tax_percentage'), f'{label}: AIT %', default=_ZERO),
        'discount_amount': to_decimal(data.get('discount_amount'), f'{label}: discount', default=_ZERO),
    }


def check_projected_po(po, *, new_lines=(), changed_line=None, changed_fields=None, removed_line=None):
    """
    Raise POAmountError if the lines being written break a rule, or if the PO they would
    produce has a negative grand total that is worse than the current one. Nothing is saved.
    """
    errors = [
        e for line in new_lines
        for e in line_amount_errors(line, label=f'Line {line.line_no}')
    ]
    if changed_line is not None:
        errors += line_amount_errors(changed_line, changed=changed_fields, label=f'Line {changed_line.line_no}')
    raise_if(errors)

    existing = list(po.line_items.select_related('vat_tax_code', 'ait_tax_code'))
    projected_lines = [
        changed_line if changed_line is not None and line.pk == changed_line.pk else line
        for line in existing
        if removed_line is None or line.pk != removed_line.pk
    ] + list(new_lines)

    adjustments = list(po.adjustments.all())
    current = po_totals(existing, adjustments)['grand_total']
    projected = po_totals(projected_lines, adjustments)['grand_total']
    raise_if([
        grand_total_error(projected, current=current),
        item_cost_error(projected_lines, adjustments, current_lines=existing,
                        current_adjustments=adjustments),
    ])


class PurchaseOrderLineItemUtils:
    """Business logic for PurchaseOrderLineItems CRUD."""

    def __init__(self, request):
        self.request = request
        self.user_company,self.user_companies = UserAccessServiceUtils(self.request).get_user_company()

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

        tagged_req_line_id = payload.get('tagged_requisition_line_id')

        if po.po_creation_mode in ('from_requisition', 'from_raised_po'):
            if not tagged_req_line_id:
                return Response(
                    {'error': 'tagged_requisition_line_id is required when adding a line item to a requisition-based PO.'},
                    status=STATUS.HTTP_400_BAD_REQUEST,
                )
            if po.po_creation_mode == 'from_raised_po' and po.requisition_id:
                valid_ids = set(
                    str(pk) for pk in po.requisition.requisition_line_items.values_list('id', flat=True)
                )
                if str(tagged_req_line_id) not in valid_ids:
                    return Response(
                        {'error': f'tagged_requisition_line_id {tagged_req_line_id} does not belong to the raised requisition for this PO.'},
                        status=STATUS.HTTP_400_BAD_REQUEST,
                    )

        challan_id, challan_error = _resolve_challan(po, payload, required=True)
        if challan_error:
            return Response({'error': challan_error}, status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee_snapshot()
        try:
            po = PurchaseOrder.objects.select_for_update().get(pk=po.pk)
            line_no = self._next_line_no(po)

            line_item = PurchaseOrderLineItems(
                purchase_order=po,
                line_no=line_no,
                challan_id=challan_id,
                item_id=item_id,
                description=payload.get('description', ''),
                order_unit_id=order_unit_id,
                vat_tax_code_id=payload.get('vat_tax_code_id'),
                ait_tax_code_id=payload.get('ait_tax_code_id'),
                tagged_requisition_line_id=tagged_req_line_id,
                created_by=employee,
                **_line_amounts(payload, f'Line {line_no}'),
            )
            check_projected_po(po, new_lines=[line_item])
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

        except POAmountError as exc:
            return Response(error_response_body(exc), status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('create_line_item failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def bulk_create_line_items(self, po_id, items):
        """Add multiple line items to a DRAFT PO in one request."""
        po, error = self._get_po(po_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

        if po.status != PurchaseOrderStatusChoices.DRAFT:
            return Response({
                'error': f'Line items can only be added to DRAFT purchase orders. Current status: {po.get_status_display()}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        if not isinstance(items, list) or not items:
            return Response(
                {'error': 'A non-empty list of line items is required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        is_requisition_based = po.po_creation_mode in ('from_requisition', 'from_raised_po')
        valid_raised_po_ids = None
        if po.po_creation_mode == 'from_raised_po' and po.requisition_id:
            valid_raised_po_ids = set(
                str(pk) for pk in po.requisition.requisition_line_items.values_list('id', flat=True)
            )

        # Validate all items before writing anything
        errors = {}
        for idx, item in enumerate(items):
            item_errors = []
            if not item.get('item_id'):
                item_errors.append('item_id is required.')
            if not item.get('order_unit_id'):
                item_errors.append('order_unit_id is required.')
            if item.get('ordered_quantity') is None:
                item_errors.append('ordered_quantity is required.')

            _, challan_error = _resolve_challan(po, item, required=True)
            if challan_error:
                item_errors.append(challan_error)

            tagged_req_line_id = item.get('tagged_requisition_line_id')
            if is_requisition_based:
                if not tagged_req_line_id:
                    item_errors.append('tagged_requisition_line_id is required for requisition-based POs.')
                elif valid_raised_po_ids is not None and str(tagged_req_line_id) not in valid_raised_po_ids:
                    item_errors.append(
                        f'tagged_requisition_line_id {tagged_req_line_id} does not belong to the raised requisition for this PO.'
                    )

            if item_errors:
                errors[f'item_{idx}'] = item_errors

        if errors:
            return Response({'error': 'Validation failed.', 'details': errors}, status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee_snapshot()
        try:
            po = PurchaseOrder.objects.select_for_update().get(pk=po.pk)
            line_no = self._next_line_no(po)
            created_items = []

            # Build every line first and check them together, so a bad line N cannot leave
            # lines 1..N-1 saved (the handler below returns a 400 without rolling back).
            new_lines = []
            for offset, item in enumerate(items):
                challan_id, _ = _resolve_challan(po, item, required=True)
                new_lines.append(PurchaseOrderLineItems(
                    purchase_order=po,
                    line_no=line_no + offset,
                    challan_id=challan_id,
                    item_id=item['item_id'],
                    description=item.get('description', ''),
                    order_unit_id=item['order_unit_id'],
                    vat_tax_code_id=item.get('vat_tax_code_id'),
                    ait_tax_code_id=item.get('ait_tax_code_id'),
                    tagged_requisition_line_id=item.get('tagged_requisition_line_id'),
                    created_by=employee,
                    **_line_amounts(item, f'Line {line_no + offset}'),
                ))
            check_projected_po(po, new_lines=new_lines)

            for line_item in new_lines:
                line_item.save()
                created_items.append(line_item)
                AuditLogMixin().log_action(
                    request=self.request,
                    action='CREATE',
                    instance=line_item,
                    changes={'line_no': line_item.line_no, 'po': po.po_no},
                )

            recalculate_po_totals(po)

            warnings = []
            violations = _check_requisition_quantity_ceiling(po, include_self=False)
            if violations:
                warnings = [_format_req_qty_violation(v) for v in violations]

            from procurement.purchase_order.serializers.purchase_order_line_item_serializers import (
                POLineItemSerializer
            )
            response_body = {
                'message': f'{len(created_items)} line item(s) added to PO {po.po_no}.',
                'data': POLineItemSerializer(created_items, many=True).data,
            }
            if warnings:
                response_body['warnings'] = warnings
            return Response(response_body, status=STATUS.HTTP_201_CREATED)

        except POAmountError as exc:
            return Response(error_response_body(exc), status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('bulk_create_line_items failed: %s', e, exc_info=True)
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

        old_item_id, old_unit_id = line_item.item_id, line_item.order_unit_id
        item_error = self._apply_item_change(line_item, payload)
        if item_error:
            return Response({'error': item_error}, status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee_snapshot()
        try:
            updatable = [
                'description', 'ordered_quantity', 'unit_price',
                'value_added_tax_percentage', 'advance_income_tax_percentage',
                'discount_amount',
            ]
            old_data = {f: str(getattr(line_item, f, '')) for f in updatable}
            old_data['item'] = str(old_item_id)
            old_data['order_unit'] = str(old_unit_id)

            label = f'Line {line_item.line_no}'
            changed_fields = set()
            for field in updatable:
                if field in payload:
                    val = payload[field]
                    if field not in ('description',):
                        val = to_decimal(val, f'{label}: {field.replace("_", " ")}')
                        if val != getattr(line_item, field):
                            changed_fields.add(field)
                    setattr(line_item, field, val)

            # A line can be moved to another of this purchase's shop bills — the
            # buyer sorts the receipts out after typing the items in.
            if 'challan_id' in payload:
                challan_id, challan_error = _resolve_challan(
                    line_item.purchase_order, payload, required=True,
                    current=line_item.challan_id,
                )
                if challan_error:
                    return Response({'error': challan_error}, status=STATUS.HTTP_400_BAD_REQUEST)
                line_item.challan_id = challan_id

            # Tax code FKs (master source of rate + GL routing)
            if 'vat_tax_code_id' in payload:
                line_item.vat_tax_code_id = payload['vat_tax_code_id']
            if 'ait_tax_code_id' in payload:
                line_item.ait_tax_code_id = payload['ait_tax_code_id']

            # Only the rules touching a value this request changes are enforced, so an
            # unrelated edit on a legacy line (e.g. its remarks) is not refused.
            check_projected_po(
                line_item.purchase_order,
                changed_line=line_item,
                changed_fields=changed_fields & set(LINE_AMOUNT_FIELDS),
            )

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

        except POAmountError as exc:
            return Response(error_response_body(exc), status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('update_line_item failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @staticmethod
    def _apply_item_change(line_item, payload):
        """
        Item and unit can only be changed on a Direct Purchase PO line. A line raised from a
        requisition (or awarded through a CS) is tied to that source line's item and unit, so
        changing them there is refused rather than silently ignored.
        Returns an error message, or None after setting any change on ``line_item``.
        """
        from inventory_management.models import Item, UnitOfMeasure

        po = line_item.purchase_order

        new_item_id = payload.get('item_id')
        new_unit_id = payload.get('order_unit_id')
        item_changed = bool(new_item_id) and str(new_item_id) != str(line_item.item_id)
        unit_changed = bool(new_unit_id) and str(new_unit_id) != str(line_item.order_unit_id)
        if not item_changed and not unit_changed:
            return None

        is_direct_line = (
            po.po_creation_mode == 'direct'
            and not line_item.tagged_requisition_line_id
            and not line_item.source_comparison_award_id
        )
        if not is_direct_line:
            what = 'Item' if item_changed else 'Unit'
            return (
                f'{what} cannot be changed on line {line_item.line_no}: it comes from a requisition. '
                f'Only lines of a Direct Purchase order can change their item or unit.'
            )

        if item_changed:
            item = Item.objects.filter(pk=new_item_id, company_id=po.company_id).first()
            if not item:
                return 'Selected item was not found for this company.'
            line_item.item = item
        if unit_changed:
            unit = UnitOfMeasure.objects.filter(pk=new_unit_id, company_id=po.company_id).first()
            if not unit:
                return 'Selected unit of measure was not found for this company.'
            line_item.order_unit = unit
        return None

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

            # Removing a line lowers the lines total; refuse it if the PO-level discount
            # would then push the grand total below zero.
            check_projected_po(po, removed_line=line_item)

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

        except POAmountError as exc:
            return Response(error_response_body(exc), status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('delete_line_item failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        
    def get_po_line_item_history(self,pk):
        try:
            po_line_item = SystemManager.validate_user_access(PurchaseOrderLineItems,pk,self.user_companies,{"purchase_order__purchase_currency__company__in":self.user_companies})
            history_queryset = CRUDLog.objects.for_object(po_line_item).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "po_line_item_id":str(po_line_item.pk),
                    "total_changes":0,
                    "message":"No history available for this PO line item",
                    "history":[]
                }
            
            # formatted history
            formatted_history=[]
            
            for log_entry in history_queryset:
                # format each history entry
                entry={
                    "id":str(log_entry.id),
                    "timestamp":localtime(log_entry.timestamp).isoformat(),
                    "action":log_entry.action,
                    "action_type":log_entry.get_action_display(),
                    "performed_by":log_entry.user_display_name,
                    "user_type": log_entry.get_user_type_display_verbose(),
                    "description": log_entry.operation or f"{log_entry.get_action_display()}",
                    "ip_address": log_entry.ip_address or "Unknown",
                }
                # Process changes if any
                changes_made=[]
                if log_entry.changes:
                    for field_name,change_data in log_entry.changes.items():
                        if not isinstance(change_data, dict):
                            old_value = 'N/A'
                            new_value = str(change_data)
                        else:
                            old_value=change_data.get('old','N/A')
                            new_value=change_data.get('new','N/A')
                        
                        change_item = {
                            "field": field_name,
                            "field_name": _format_field_name(field_name),
                            "old_value": str(old_value),
                            "new_value": str(new_value),
                            "display": _format_change_display(field_name, old_value, new_value)
                        }
                        changes_made.append(change_item)
                
                entry["changes_made"] = changes_made
                entry["changes_count"] = len(changes_made)
                
                # Create summary
                if log_entry.action == 'CREATE':
                    entry["summary"] = "PO Line item created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "PO Line item deleted"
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
            # Get creation and last modification info
            creation_log = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()
            
            # Build response
            response_data = {
                "po_line_item_pk":po_line_item.id,
                "purchase_order_no":po_line_item.purchase_order.po_no,
                "line_no":po_line_item.line_no,
                "item":po_line_item.item.name,
                "description":po_line_item.description,
                "ordered_quantity":po_line_item.ordered_quantity,
                "order_unit":str(po_line_item.order_unit),
                "unit_price":po_line_item.unit_price,
                "value_added_tax_percentage":po_line_item.value_added_tax_percentage,
                "value_added_tax_amount":po_line_item.value_added_tax_amount,
                "advance_income_tax_percentage":po_line_item.advance_income_tax_percentage,
                "advance_income_tax_amount":po_line_item.advance_income_tax_amount,
                "discount_amount":po_line_item.discount_amount,
                "line_total":po_line_item.line_total,
                "received_quantity":po_line_item.received_quantity,
                "billed_quantity":po_line_item.billed_quantity,
                "total_changes": history_queryset.count(),
                "history": formatted_history
            }
            
            # Add creation info if available
            if creation_log:
                response_data["created_at"] = localtime(creation_log.timestamp).isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
                response_data["created_by_ip"] = creation_log.ip_address or "Unknown"
            
            # Add last modification info if available
            if last_modification:
                response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
                response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"
            
            logger.info(f"Retrieved {len(formatted_history)} history records for PO Line Item")
            
            return response_data
        
        except PurchaseOrderLineItems.DoesNotExist:
            logger.warning(f"PO Line Item with ID {pk} does not exist.")
            raise ValidationError(f"PO Line Item with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching PO Line Item history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching PO Line Item history: {str(e)}", exc_info=True)
            raise




