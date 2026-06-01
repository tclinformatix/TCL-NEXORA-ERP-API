import logging
from decimal import Decimal, ROUND_HALF_UP
from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError

from rest_framework.response import Response
from rest_framework import status as STATUS

from system_manager.error_flattener import flatten_error
from snapshot.models import EmployeeModelSnapshot
from authentication.user_handler import UserHandler
from audit.mixins import AuditLogMixin

from procurement.purchase_order.models import (
    PurchaseOrder, PurchaseOrderLineItems, PurchaseOrderStatusChoices,
    RequisitionRaisedForPO,
)
from procurement.transaction_log.utils.transaction_log_utils import TransactionLogUtils
from procurement.transaction_log.models import TransactionType
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst
from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval
from snapshot.models import CompanyModelSnapShot
from sync_consumer.utils import HRMServiceClient

NOTIFICATION_LINK_DICT = {
    'Purchase Order': 'procurement/purchase-orders/{id}?company_id={company_id}'
}

logger = logging.getLogger(__name__)

_THREE = Decimal('0.001')
_ZERO = Decimal('0')

# â”€â”€ Standalone helpers (imported by quotation_comparison_utils) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


def recalculate_po_totals(po):
    """
    Recompute all line-level VAT/AIT amounts and line_total,
    then aggregate into the PO header using .update() to avoid recursion.

    Called after every PO line item create / update / delete.
    Also called by _generate_pos_from_cs().
    """
    lines = list(po.line_items.all())
    subtotal = _ZERO
    total_vat = _ZERO
    total_ait = _ZERO
    total_discount = _ZERO

    for line in lines:
        base = (line.unit_price * line.ordered_quantity).quantize(_THREE, rounding=ROUND_HALF_UP)

        vat_amount = (
            base * line.value_added_tax_percentage / Decimal('100')
        ).quantize(_THREE, rounding=ROUND_HALF_UP)

        ait_amount = (
            base * line.advance_income_tax_percentage / Decimal('100')
        ).quantize(_THREE, rounding=ROUND_HALF_UP)

        line_total = (
            base + vat_amount - ait_amount - line.discount_amount
        ).quantize(_THREE, rounding=ROUND_HALF_UP)

        PurchaseOrderLineItems.objects.filter(pk=line.pk).update(
            value_added_tax_amount=vat_amount,
            advance_income_tax_amount=ait_amount,
            line_total=line_total,
        )

        subtotal += base
        total_vat += vat_amount
        total_ait += ait_amount
        total_discount += line.discount_amount

    grand_total = (
        subtotal + total_vat - total_ait - total_discount
        + po.others_additional_particulars_amount
    ).quantize(_THREE, rounding=ROUND_HALF_UP)

    PurchaseOrder.objects.filter(pk=po.pk).update(
        subtotal=subtotal,
        value_added_tax_amount=total_vat,
        advance_income_tax_amount=total_ait,
        discount_amount=total_discount,
        grand_total=grand_total,
    )
    # Keep in-memory state consistent for callers that hold this instance
    po.subtotal = subtotal
    po.value_added_tax_amount = total_vat
    po.advance_income_tax_amount = total_ait
    po.discount_amount = total_discount
    po.grand_total = grand_total


def _resolve_default_currency(company_snapshot=None):
    """
    Return (purchase_currency, exchange_currency, exchange_rate=1)
    using the company's configured base currency.

    Used when generating CS-approved POs where no currency was explicitly specified.
    Falls back to the first active currency if AccountingConfig is not configured.
    """
    from accounting.models import Currency

    # Try company AccountingConfig
    try:
        from accounting.models import CompanyAccountingConfig
        config = (
            CompanyAccountingConfig.objects.filter(
                company_reference_id=company_snapshot.reference_id
            ).first()
            if company_snapshot
            else None
        )
        if config and config.base_currency_id:
            currency = Currency.objects.get(pk=config.base_currency_id)
            return currency, currency, Decimal('1')
    except Exception:
        pass

    # Fallback: first active currency
    currency = Currency.objects.filter(is_active=True).first()
    if currency:
        return currency, currency, Decimal('1')

    raise ValidationError(
        'No active currency found. Please configure currencies before creating purchase orders.'
    )


# â”€â”€ PurchaseOrderUtils â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


class PurchaseOrderUtils:
    """Business logic for PurchaseOrder management."""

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

    def _get_po(self, pk):
        try:
            return PurchaseOrder.objects.select_related(
                'requisition', 'supplier', 'source_rfq',
                'purchase_currency', 'exchange_currency',
                'terms_and_conditions', 'purchaser', 'created_by',
                'approved_by', 'last_updated_by',
            ).prefetch_related('line_items').get(pk=pk), None
        except PurchaseOrder.DoesNotExist:
            return None, 'Purchase Order not found.'

    # â”€â”€ Fetch â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def fetch_pos(self, params):
        """Return filtered queryset of PurchaseOrders."""
        qs = PurchaseOrder.objects.select_related(
            'supplier', 'requisition', 'source_rfq', 'purchase_currency'
        )

        if params.get('status'):
            qs = qs.filter(status=params['status'])
        if params.get('supplier'):
            qs = qs.filter(supplier_id=params['supplier'])
        if params.get('rfq'):
            qs = qs.filter(source_rfq_id=params['rfq'])
        if params.get('raised_for_po'):
            qs = qs.filter(requisition_id=params['raised_for_po'])
        if params.get('date_from'):
            qs = qs.filter(created_at__date__gte=params['date_from'])
        if params.get('date_to'):
            qs = qs.filter(created_at__date__lte=params['date_to'])

        return qs.order_by('-created_at')

    def get_po_detail(self, pk):
        return self._get_po(pk)

    # â”€â”€ Create Direct PO (Flow 1) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @transaction.atomic
    def create_direct_po(self, payload):
        """
        Flow 1: Create a direct PO from a RequisitionRaisedForPO.
        Supplier is required. At least one line item must be provided.
        Sets raised_for_po.status = PO_CREATED.
        """
        employee = self._get_employee_snapshot()

        raised_for_po_id = payload.get('raised_for_po_id')
        if not raised_for_po_id:
            return Response(
                {'error': 'raised_for_po_id is required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        try:
            raised_for_po = RequisitionRaisedForPO.objects.select_for_update().get(
                pk=raised_for_po_id
            )
        except RequisitionRaisedForPO.DoesNotExist:
            return Response(
                {'error': 'Raised Requisition for PO not found.'},
                status=STATUS.HTTP_404_NOT_FOUND,
            )

        if raised_for_po.status not in ('PENDING', 'RFQ'):
            return Response({
                'error': (
                    f'A direct PO can only be created from a PENDING or RFQ '
                    f'Raised Requisition. Current status: {raised_for_po.get_status_display()}.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        supplier_id = payload.get('supplier_id')
        if not supplier_id:
            return Response(
                {'error': 'supplier_id is required for a direct Purchase Order.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        line_items_data = payload.get('line_items', [])
        if not line_items_data:
            return Response(
                {'error': 'At least one line item is required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        # Resolve required FK fields
        purchase_currency_id = payload.get('purchase_currency_id')
        exchange_currency_id = payload.get('exchange_currency_id')

        if not purchase_currency_id or not exchange_currency_id:
            return Response(
                {'error': 'purchase_currency_id and exchange_currency_id are required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        expected_delivery_date = payload.get('expected_delivery_date')
        delivery_address = payload.get('delivery_address', '')
        if not expected_delivery_date:
            return Response(
                {'error': 'expected_delivery_date is required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        try:
            # Create PO header
            po = PurchaseOrder(
                requisition=raised_for_po,
                supplier_id=supplier_id,
                purchase_currency_id=purchase_currency_id,
                exchange_currency_id=exchange_currency_id,
                exchange_rate=Decimal(str(payload.get('exchange_rate', '1'))),
                expected_delivery_date=expected_delivery_date,
                delivery_address=delivery_address,
                terms_and_conditions_id=payload.get('terms_and_conditions_id'),
                remarks=payload.get('remarks', ''),
                purchaser=employee,
                created_by=employee,
            )
            po.save()

            # Create line items
            for idx, li_data in enumerate(line_items_data, start=1):
                item_id = li_data.get('item_id')
                order_unit_id = li_data.get('order_unit_id')
                ordered_quantity = li_data.get('ordered_quantity', 0)
                unit_price = li_data.get('unit_price', 0)

                if not item_id or not order_unit_id:
                    raise ValidationError(
                        f'Line {idx}: item_id and order_unit_id are required.'
                    )

                PurchaseOrderLineItems.objects.create(
                    purchase_order=po,
                    line_no=idx,
                    item_id=item_id,
                    description=li_data.get('description', ''),
                    ordered_quantity=Decimal(str(ordered_quantity)),
                    order_unit_id=order_unit_id,
                    unit_price=Decimal(str(unit_price)),
                    value_added_tax_percentage=Decimal(
                        str(li_data.get('value_added_tax_percentage', 0))
                    ),
                    advance_income_tax_percentage=Decimal(
                        str(li_data.get('advance_income_tax_percentage', 0))
                    ),
                    discount_amount=Decimal(str(li_data.get('discount_amount', 0))),
                    tagged_requisition_line_id=li_data.get('tagged_requisition_line_id'),
                    created_by=employee,
                )

            recalculate_po_totals(po)

            # Transition raised_for_po.status â†’ PO_CREATED
            raised_for_po.status = 'PO_CREATED'
            raised_for_po.last_updated_by = employee
            raised_for_po.save(update_fields=['status', 'last_updated_at', 'last_updated_by'])

            AuditLogMixin().log_action(
                request=self.request,
                action='CREATE',
                instance=po,
                changes={'po_no': po.po_no, 'supplier': str(supplier_id)},
            )
            TransactionLogUtils.log(
                transaction_type=TransactionType.PO_CREATED_DIRECT,
                description=(
                    f'Direct Purchase Order {po.po_no} created from '
                    f'{raised_for_po}.'
                ),
                request=self.request,
                raised_for_po=raised_for_po,
                purchase_order=po,
                metadata={'po_no': po.po_no},
                performed_by=employee,
            )

            # Re-fetch with totals
            po.refresh_from_db()

            from procurement.purchase_order.serializers.purchase_order_serializers import (
                PODetailSerializer
            )
            return Response({
                'message': f'Purchase Order {po.po_no} created successfully.',
                'data': PODetailSerializer(po).data,
            }, status=STATUS.HTTP_201_CREATED)

        except ValidationError as e:
            raise
        except Exception as e:
            logger.error('create_direct_po failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # â”€â”€ Update â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @transaction.atomic
    def update_po(self, instance, payload):
        """Update DRAFT PO header fields."""
        if instance.status not in [PurchaseOrderStatusChoices.DRAFT,PurchaseOrderStatusChoices.REJECTED]:
            return Response({
                'error': f'Only DRAFT/REJECTED purchase orders can be updated. Current status: {instance.get_status_display()}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee_snapshot()
        try:
            updatable = [
                'supplier_id', 'terms_and_conditions_id', 'expected_delivery_date',
                'delivery_address', 'remarks', 'exchange_rate',
                'purchase_currency_id', 'exchange_currency_id',
                'others_additional_particulars', 'others_additional_particulars_amount',
                'value_added_tax_percentage', 'advance_income_tax_percentage',
                'discount_amount',
            ]
            for field in updatable:
                if field in payload:
                    setattr(instance, field, payload[field])

            instance.last_updated_by = employee
            instance.save()

            from procurement.purchase_order.serializers.purchase_order_serializers import (
                PODetailSerializer
            )
            return Response({
                'message': f'Purchase Order {instance.po_no} updated.',
                'data': PODetailSerializer(instance).data,
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('update_po failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # â”€â”€ Submit â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @transaction.atomic
    def submit_po(self, instance):
        """
        Transition DRAFT â†’ PENDING_APPROVAL.
        Requires: supplier set, â‰¥1 line item.
        """
        if instance.status not in [PurchaseOrderStatusChoices.DRAFT,PurchaseOrderStatusChoices.REJECTED]:
            return Response({
                'error': (
                    f'Only DRAFT/REJECTED purchase orders can be submitted. '
                    f'Current status: {instance.get_status_display()}.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        if not instance.supplier_id:
            return Response({
                'error': 'A supplier must be assigned before submitting the Purchase Order.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        if not instance.line_items.exists():
            return Response({
                'error': 'At least one line item is required before submitting.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee_snapshot()
        try:
            old_status = instance.status
            instance.status = PurchaseOrderStatusChoices.PENDING_APPROVAL
            instance.last_updated_by = employee
            instance.save(update_fields=['status', 'last_updated_at', 'last_updated_by'])

            # Signatory Approval
            content_type = ContentType.objects.get_for_model(instance)
            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            title = f'Approval Required for {model_name}.'
            description = f'{model_name} requires approval.'

            has_previous_approvals = ERPSignatoryApproval.all_objects.filter(
                task_content_type=content_type,
                task_object_id=str(instance.pk),
            ).exists()

            if has_previous_approvals:
                ERPSignatoryApproval.reset_all_approvals(instance)
                ERPSignatoryApproval.notify_current_layer(instance, title, description, model_name)
            else:
                engine = ERPSignatoryEngine.objects.get(
                    task_content_type=content_type,
                    company__reference_id=instance.purchaser.company_reference_id,
                )
                ERPSignatoryApproval.create_approvals_for_task(instance, engine, {})

            AuditLogMixin().log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes={'status': {'old': old_status, 'new': instance.status}},
            )
            TransactionLogUtils.log(
                transaction_type=TransactionType.PO_SUBMITTED,
                description=f'Purchase Order {instance.po_no} submitted for approval.',
                request=self.request,
                raised_for_po=instance.requisition,
                rfq=instance.source_rfq,
                purchase_order=instance,
                metadata={'po_no': instance.po_no},
                performed_by=employee,
            )

            return Response({
                'message': f'Purchase Order {instance.po_no} submitted for approval.',
                'data': {
                    'id': str(instance.id),
                    'po_no': instance.po_no,
                    'status': instance.status,
                }
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('submit_po failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # â”€â”€ Approve â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    # Won't be needing now as directly from signatory approval workflow
    @transaction.atomic
    def approve_po(self, instance):
        """
        Transition PENDING_APPROVAL â†’ APPROVED.
        If all POs for the linked raised_for_po are now APPROVED,
        sets raised_for_po.status â†’ PO_APPROVED.
        """
        if instance.status != PurchaseOrderStatusChoices.PENDING_APPROVAL:
            return Response({
                'error': (
                    f'Only PENDING_APPROVAL purchase orders can be approved. '
                    f'Current status: {instance.get_status_display()}.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee_snapshot()
        try:
            old_status = instance.status
            instance.status = PurchaseOrderStatusChoices.APPROVED
            instance.approved_at = timezone.now()
            instance.approved_by = employee
            instance.last_updated_by = employee
            instance.save(update_fields=[
                'status', 'approved_at', 'approved_by',
                'last_updated_at', 'last_updated_by',
            ])

            AuditLogMixin().log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes={'status': {'old': old_status, 'new': instance.status}},
            )
            TransactionLogUtils.log(
                transaction_type=TransactionType.PO_APPROVED,
                description=f'Purchase Order {instance.po_no} approved.',
                request=self.request,
                raised_for_po=instance.requisition,
                purchase_order=instance,
                metadata={'po_no': instance.po_no},
                performed_by=employee,
            )

            # Check if all POs for this raised_for_po are now APPROVED
            if instance.requisition_id:
                raised_for_po = instance.requisition
                non_approved = raised_for_po.purchase_orders.exclude(
                    status__in=(
                        PurchaseOrderStatusChoices.APPROVED,
                        PurchaseOrderStatusChoices.CANCELLED,
                    )
                ).exists()
                if not non_approved:
                    raised_for_po.status = 'PO_APPROVED'
                    raised_for_po.last_updated_by = employee
                    raised_for_po.save(update_fields=['status', 'last_updated_at', 'last_updated_by'])

            return Response({
                'message': f'Purchase Order {instance.po_no} approved.',
                'data': {
                    'id': str(instance.id),
                    'po_no': instance.po_no,
                    'status': instance.status,
                    'approved_at': instance.approved_at.isoformat(),
                }
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('approve_po failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # â”€â”€ Reject â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    # Won't be needing now as directly from signatory approval workflow
    @transaction.atomic
    def reject_po(self, instance, payload):
        """Transition PENDING_APPROVAL â†’ DRAFT (rejection_reason required)."""
        if instance.status != PurchaseOrderStatusChoices.PENDING_APPROVAL:
            return Response({
                'error': (
                    f'Only PENDING_APPROVAL purchase orders can be rejected back to Draft. '
                    f'Current status: {instance.get_status_display()}.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        rejection_reason = payload.get('rejection_reason', '').strip()
        if not rejection_reason:
            return Response(
                {'error': 'rejection_reason is required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        employee = self._get_employee_snapshot()
        try:
            old_status = instance.status
            instance.status = PurchaseOrderStatusChoices.DRAFT
            instance.last_updated_by = employee
            instance.save(update_fields=['status', 'last_updated_at', 'last_updated_by'])

            AuditLogMixin().log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes={
                    'status': {'old': old_status, 'new': instance.status},
                    'rejection_reason': rejection_reason,
                },
            )
            TransactionLogUtils.log(
                transaction_type=TransactionType.PO_REJECTED,
                description=f'Purchase Order {instance.po_no} rejected back to Draft.',
                request=self.request,
                purchase_order=instance,
                metadata={'po_no': instance.po_no, 'rejection_reason': rejection_reason},
                performed_by=employee,
            )

            return Response({
                'message': f'Purchase Order {instance.po_no} rejected back to Draft.',
                'data': {'id': str(instance.id), 'po_no': instance.po_no, 'status': instance.status},
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('reject_po failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # â”€â”€ Assign Supplier (Flow 3) â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @transaction.atomic
    def assign_supplier_to_po(self, instance, payload):
        """
        Assign a supplier to a Flow-3 PO that currently has no supplier.
        PO must be PENDING_APPROVAL, supplier currently null, source_rfq must be set.
        Status stays PENDING_APPROVAL after assignment.
        """
        if instance.status != PurchaseOrderStatusChoices.PENDING_APPROVAL:
            return Response({
                'error': (
                    f'Supplier can only be assigned to a PENDING_APPROVAL purchase order. '
                    f'Current status: {instance.get_status_display()}.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        if instance.supplier_id:
            return Response({
                'error': f'This Purchase Order already has supplier: {instance.supplier.supplier_name}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        if not instance.source_rfq_id:
            return Response({
                'error': 'Supplier can only be assigned this way for POs linked to an RFQ/CS.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        supplier_id = payload.get('supplier_id')
        if not supplier_id:
            return Response(
                {'error': 'supplier_id is required.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        employee = self._get_employee_snapshot()
        try:
            instance.supplier_id = supplier_id
            instance.last_updated_by = employee
            instance.save(update_fields=['supplier', 'last_updated_at', 'last_updated_by'])

            AuditLogMixin().log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes={'supplier_assigned': str(supplier_id)},
            )
            TransactionLogUtils.log(
                transaction_type=TransactionType.PO_SUPPLIER_ASSIGNED,
                description=f'Supplier assigned to Purchase Order {instance.po_no}.',
                request=self.request,
                rfq=instance.source_rfq,
                purchase_order=instance,
                metadata={
                    'po_no': instance.po_no,
                    'supplier_id': str(supplier_id),
                },
                performed_by=employee,
            )

            return Response({
                'message': f'Supplier assigned to Purchase Order {instance.po_no}.',
                'data': {
                    'id': str(instance.id),
                    'po_no': instance.po_no,
                    'supplier_id': str(supplier_id),
                    'status': instance.status,
                }
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('assign_supplier_to_po failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # â”€â”€ Cancel â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @transaction.atomic
    def cancel_po(self, instance):
        """
        Cancel a PO. Blocked if:
        - Status is already CANCELLED or is in a received/billed/closed state.
        - The PO's source_rfq has an active CS (DRAFT / PENDING_APPROVAL).
        """
        non_cancellable = {
            PurchaseOrderStatusChoices.CANCELLED,
            PurchaseOrderStatusChoices.PARTIALLY_RECEIVED,
            PurchaseOrderStatusChoices.FULLY_RECEIVED,
            PurchaseOrderStatusChoices.PARTIALLY_BILLED,
            PurchaseOrderStatusChoices.FULLY_BILLED,
            PurchaseOrderStatusChoices.CLOSED,
        }
        if instance.status in non_cancellable:
            return Response({
                'error': (
                    f'Purchase Order cannot be cancelled in {instance.get_status_display()} status.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        # Block if source RFQ has an active CS
        if instance.source_rfq_id:
            from procurement.quotation.models import SupplierQuotationComparison
            active_cs = SupplierQuotationComparison.objects.filter(
                rfq=instance.source_rfq_id,
                comparison_status__in=('DRAFT', 'PENDING_APPROVAL'),
            ).exists()
            if active_cs:
                return Response({
                    'error': (
                        'Cannot cancel this Purchase Order: it is linked to an active '
                        'Comparative Statement. Cancel the CS first.'
                    )
                }, status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee_snapshot()
        try:
            old_status = instance.status
            instance.status = PurchaseOrderStatusChoices.CANCELLED
            instance.last_updated_by = employee
            instance.save(update_fields=['status', 'last_updated_at', 'last_updated_by'])

            AuditLogMixin().log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes={'status': {'old': old_status, 'new': instance.status}},
            )
            TransactionLogUtils.log(
                transaction_type=TransactionType.PO_CANCELLED,
                description=f'Purchase Order {instance.po_no} cancelled.',
                request=self.request,
                raised_for_po=instance.requisition,
                purchase_order=instance,
                metadata={'po_no': instance.po_no},
                performed_by=employee,
            )

            return Response({
                'message': f'Purchase Order {instance.po_no} cancelled.',
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('cancel_po failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # â”€â”€ Status History â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def get_po_status_history(self, pk):
        """Return CRUDLog + TransactionLog entries for a PO."""
        from audit.models import CRUDLog
        from procurement.transaction_log.models import ProcurementTransactionLog
        from procurement.transaction_log.serializers.transaction_log_serializers import (
            TransactionLogSerializer
        )
        from django.contrib.contenttypes.models import ContentType

        try:
            po, error = self._get_po(pk)
            if error:
                return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

            ct = ContentType.objects.get_for_model(PurchaseOrder)
            crud_logs = CRUDLog.objects.filter(
                content_type=ct, object_id=str(pk)
            ).order_by('timestamp')

            history = []
            for log in crud_logs:
                history.append({
                    'timestamp': log.timestamp.isoformat(),
                    'action': log.action,
                    'changed_by': getattr(log.performed_by, 'employee_full_name', None),
                    'changes': log.changes_made,
                })

            transaction_logs = ProcurementTransactionLog.objects.filter(
                purchase_order=po
            ).order_by('performed_at')

            return Response({
                'po_no': po.po_no,
                'current_status': po.get_status_display(),
                'history': history,
                'transaction_log': TransactionLogSerializer(transaction_logs, many=True).data,
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('get_po_status_history pk=%s failed: %s', pk, e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Signatory hooks ──────────────────────────────────────────────────────

    @staticmethod
    @transaction.atomic
    def post_approval_logic(task_object_id):
        from system_manager.signatory_layer.models import ERPSignatoryApproval
        po = PurchaseOrder.objects.select_related('requisition', 'created_by').get(pk=task_object_id)
        final_approver = ERPSignatoryApproval.get_final_approver(po)
        approver_employee = final_approver.action_by if final_approver else None

        po.status = PurchaseOrderStatusChoices.APPROVED
        po.approved_at = timezone.now()
        po.approved_by = approver_employee
        po.save(update_fields=['status', 'approved_at', 'approved_by'])

        if po.requisition_id:
            raised_for_po = po.requisition
            all_done = not raised_for_po.purchase_orders.exclude(
                status__in=(
                    PurchaseOrderStatusChoices.APPROVED,
                    PurchaseOrderStatusChoices.CANCELLED,
                )
            ).exists()
            if all_done:
                raised_for_po.status = 'PO_APPROVED'
                raised_for_po.save(update_fields=['status', 'last_updated_at'])

        TransactionLogUtils.log(
            transaction_type=TransactionType.PO_APPROVED,
            description=f'Purchase Order {po.po_no} approved.',
            purchase_order=po,
            raised_for_po=po.requisition,
            metadata={'po_no': po.po_no},
            performed_by=approver_employee,
        )

        PurchaseOrderUtils._notify_purchaser(
            po,
            title=f'Purchase Order {po.po_no} Approved',
            description=f'Purchase Order {po.po_no} has been approved.',
        )

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(task_object_id):
        po = PurchaseOrder.objects.select_related('requisition', 'created_by').get(pk=task_object_id)
        po.status = PurchaseOrderStatusChoices.REJECTED
        po.save(update_fields=['status'])

        TransactionLogUtils.log(
            transaction_type=TransactionType.PO_REJECTED,
            description=f'Purchase Order {po.po_no} rejected.',
            purchase_order=po,
            raised_for_po=po.requisition,
            metadata={'po_no': po.po_no},
            performed_by=po.last_updated_by,
        )

        PurchaseOrderUtils._notify_purchaser(
            po,
            title=f'Purchase Order {po.po_no} Rejected',
            description=f'Purchase Order {po.po_no} has been rejected. Modify and resubmit if required.',
        )

    @staticmethod
    def _notify_purchaser(po: PurchaseOrder, title: str, description: str):
        notified_by = po.purchaser or po.created_by
        if not notified_by:
            return

        path_template = NOTIFICATION_LINK_DICT.get('Purchase Order')
        if not path_template:
            return

        company_snapshot = CompanyModelSnapShot.objects.filter(
            reference_id=notified_by.company_reference_id
        ).first()
        if not company_snapshot:
            return

        link = path_template.format(id=po.pk, company_id=company_snapshot.id)

        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': notified_by.employee_id,
            'company_id': notified_by.company_reference_id,
            'link': link,
            'title': title,
            'description': description,
        })

    @staticmethod
    def get_main_status(task_object_id):
        po = PurchaseOrder.objects.get(pk=task_object_id)
        return po.status.lower()



