import logging
from django.db import transaction
from django.db.models import Q, Count
from django.utils import timezone

from rest_framework.response import Response
from rest_framework import status as STATUS

from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.models import EmployeeModelSnapshot
from authentication.user_handler import UserHandler
from audit.mixins import AuditLogMixin

from procurement.purchase_order.models import RequisitionRaisedForPO, PurchaseOrder
from procurement.quotation.models import (
    RequestForQuotation, RFQLineItem, SupplierQuotation, RFQStatus
)
from procurement.transaction_log.utils.transaction_log_utils import TransactionLogUtils
from procurement.transaction_log.models import TransactionType

logger = logging.getLogger(__name__)


class RFQUtils:
    """
    Business logic for RequestForQuotation (RFQ) management.

    Handles three procurement flows:
        Flow 1/2: Raise RFQ from a RequisitionRaisedForPO
        Flow 3:   Raise RFQ from a PENDING_APPROVAL PurchaseOrder
    """

    def __init__(self, request):
        self.request = request
        self._user_access_service_utils = None

    @property
    def user_access_service_utils(self):
        if self._user_access_service_utils is None:
            self._user_access_service_utils = UserAccessServiceUtils(self.request)
        return self._user_access_service_utils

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

    def _get_user_company(self):
        company, _ = self.user_access_service_utils.get_user_company()
        return company

    def _get_base_queryset(self):
        """Company-scoped queryset for RFQs via either source path."""
        try:
            company = self._get_user_company()
        except Exception:
            return RequestForQuotation.objects.none()

        return RequestForQuotation.objects.filter(
            Q(raised_requisition_for_po__requisition_no__project__project_type__company=company)
            | Q(po__requisition__requisition_no__project__project_type__company=company)
        ).distinct().select_related(
            'raised_requisition_for_po',
            'po',
            'created_by',
            'last_updated_by',
            'terms_and_conditions',
        ).prefetch_related('selected_suppliers', 'rfq_line_items', 'supplier_quotations')

    # â”€â”€ Fetch & Detail â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def fetch_rfqs(self, params):
        """Return filtered queryset of RFQs for the current company."""
        qs = self._get_base_queryset()

        if params.get('status'):
            qs = qs.filter(status=params['status'])
        if params.get('raised_requisition_for_po'):
            qs = qs.filter(raised_requisition_for_po_id=params['raised_requisition_for_po'])
        if params.get('po'):
            qs = qs.filter(po_id=params['po'])
        if params.get('date_from'):
            qs = qs.filter(created_at__date__gte=params['date_from'])
        if params.get('date_to'):
            qs = qs.filter(created_at__date__lte=params['date_to'])
        if params.get('supplier'):
            qs = qs.filter(selected_suppliers__id=params['supplier'])

        return qs.order_by('-created_at')

    def get_rfq_detail(self, pk):
        """Return a single RFQ instance with prefetched relations."""
        try:
            return self._get_base_queryset().get(pk=pk), None
        except RequestForQuotation.DoesNotExist:
            return None, 'RFQ not found.'

    def get_fetch_statistics(self, queryset):
        """Compute status breakdown counts over the queryset."""
        stats = {s: 0 for s in RFQStatus.values}
        for row in queryset.values('status').annotate(count=Count('id')):
            stats[row['status']] = row['count']
        return {
            'total_count': queryset.count(),
            'status_breakdown': {
                k: {'label': RFQStatus(k).label, 'count': v}
                for k, v in stats.items()
            },
        }

    # â”€â”€ Create â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @transaction.atomic
    def raise_rfq_from_requisition(self, payload):
        """
        Flow 1/2: Create an RFQ from a RequisitionRaisedForPO.

        - raised_for_po must be in PENDING or RFQ status.
        - Auto-creates SupplierQuotation (PENDING) for each selected supplier.
        - If auto_populate_lines=True, creates RFQLineItem for each requisition line item.
        - Updates raised_for_po.status â†’ RFQ.
        """
        employee = self._get_employee_snapshot()

        raised_for_po_id = payload.get('raised_for_po_id')
        selected_supplier_ids = payload.get('selected_supplier_ids', [])
        auto_populate_lines = payload.get('auto_populate_lines', True)
        deadline = payload.get('deadline')
        notes = payload.get('notes')
        delivery_location = payload.get('delivery_location', '')
        item_required_delivery_date = payload.get('item_required_delivery_date')
        terms_and_conditions_id = payload.get('terms_and_conditions_id')

        # â”€â”€ Validations â”€â”€
        if not raised_for_po_id:
            return Response({'error': 'raised_for_po_id is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)
        if not selected_supplier_ids:
            return Response({'error': 'At least one supplier must be selected.'}, status=STATUS.HTTP_400_BAD_REQUEST)
        if not deadline:
            return Response({'error': 'deadline is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)
        if not delivery_location:
            return Response({'error': 'delivery_location is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            raised_for_po = RequisitionRaisedForPO.objects.get(pk=raised_for_po_id)
        except RequisitionRaisedForPO.DoesNotExist:
            return Response({'error': 'Requisition Raised for PO not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

        if raised_for_po.status not in ('PENDING', 'RFQ'):
            return Response({
                'error': (
                    f'Requisition Raised for PO must be in PENDING or RFQ status to raise an RFQ. '
                    f'Current status: {raised_for_po.get_status_display()}.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        if not employee:
            return Response({'error': 'Could not resolve employee snapshot for current user.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            from supplier_management.models import Supplier
            suppliers = list(Supplier.objects.filter(id__in=selected_supplier_ids))
            if len(suppliers) != len(set(selected_supplier_ids)):
                return Response({'error': 'One or more supplier IDs are invalid.'}, status=STATUS.HTTP_400_BAD_REQUEST)

            # Create RFQ
            rfq = RequestForQuotation(
                raised_requisition_for_po=raised_for_po,
                deadline=deadline,
                notes=notes,
                delivery_location=delivery_location,
                item_required_delivery_date=item_required_delivery_date,
                created_by=employee,
            )
            if terms_and_conditions_id:
                rfq.terms_and_conditions_id = terms_and_conditions_id
            rfq.save()

            # Assign suppliers M2M
            rfq.selected_suppliers.set(suppliers)

            # Auto-populate RFQ line items from requisition line items
            if auto_populate_lines:
                req_lines = raised_for_po.requisition_line_items.all()
                for idx, req_line in enumerate(req_lines, start=1):
                    from decimal import Decimal as _D, ROUND_HALF_UP as _RHU
                    qty = _D(str(req_line.requisition_quantity)).quantize(_D('0.001'), rounding=_RHU)
                    RFQLineItem.objects.create(
                        rfq=rfq,
                        line_no=idx,
                        tagged_requisition_line=req_line,
                        quantity=qty,
                        description=getattr(req_line, 'specification', None) or '',
                    )

            # Create SupplierQuotation (PENDING) for each selected supplier
            for supplier in suppliers:
                SupplierQuotation.objects.create(
                    rfq=rfq,
                    supplier=supplier,
                    created_by=employee,
                )
                TransactionLogUtils.log(
                    transaction_type=TransactionType.QUOTATION_CREATED,
                    description=f'Supplier quotation created for {supplier.supplier_name} on RFQ {rfq.rfq_no}.',
                    request=self.request,
                    raised_for_po=raised_for_po,
                    rfq=rfq,
                    metadata={'supplier_name': supplier.supplier_name},
                    performed_by=employee,
                )

            # Update raised_for_po status â†’ RFQ
            raised_for_po.status = 'RFQ'
            raised_for_po.last_updated_by = employee
            raised_for_po.save(update_fields=['status', 'last_updated_at', 'last_updated_by'])

            # Audit log
            AuditLogMixin().log_action(
                request=self.request,
                action='CREATE',
                instance=rfq,
                changes={'rfq_no': rfq.rfq_no, 'source': 'requisition'},
            )

            # Transaction log
            TransactionLogUtils.log(
                transaction_type=TransactionType.RFQ_RAISED_FROM_REQ,
                description=(
                    f'RFQ {rfq.rfq_no} raised from Requisition Raised for PO '
                    f'(ID: {raised_for_po.id}) with {len(suppliers)} supplier(s).'
                ),
                request=self.request,
                raised_for_po=raised_for_po,
                rfq=rfq,
                metadata={
                    'rfq_no': rfq.rfq_no,
                    'supplier_count': len(suppliers),
                    'line_items_populated': auto_populate_lines,
                },
                performed_by=employee,
            )

            rfq.refresh_from_db()
            return Response({
                'message': f'RFQ {rfq.rfq_no} raised successfully.',
                'data': {'id': str(rfq.id), 'rfq_no': rfq.rfq_no},
            }, status=STATUS.HTTP_201_CREATED)

        except Exception as e:
            logger.error('raise_rfq_from_requisition failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def raise_rfq_from_po(self, payload):
        """
        Flow 3: Create an RFQ from a PENDING_APPROVAL PurchaseOrder.

        - PO must be in PENDING_APPROVAL status.
        - No existing active (non-CANCELLED) RFQ may be linked to this PO.
        - Auto-populates RFQ line items from PO line items if auto_populate_lines=True.
        - Does NOT change PO status (stays PENDING_APPROVAL).
        """
        employee = self._get_employee_snapshot()

        po_id = payload.get('po_id')
        selected_supplier_ids = payload.get('selected_supplier_ids', [])
        auto_populate_lines = payload.get('auto_populate_lines', True)
        deadline = payload.get('deadline')
        notes = payload.get('notes')
        delivery_location = payload.get('delivery_location', '')
        item_required_delivery_date = payload.get('item_required_delivery_date')
        terms_and_conditions_id = payload.get('terms_and_conditions_id')

        # â”€â”€ Validations â”€â”€
        if not po_id:
            return Response({'error': 'po_id is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)
        if not selected_supplier_ids:
            return Response({'error': 'At least one supplier must be selected.'}, status=STATUS.HTTP_400_BAD_REQUEST)
        if not deadline:
            return Response({'error': 'deadline is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)
        if not delivery_location:
            return Response({'error': 'delivery_location is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            po = PurchaseOrder.objects.get(pk=po_id)
        except PurchaseOrder.DoesNotExist:
            return Response({'error': 'Purchase Order not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

        if po.status != 'PENDING_APPROVAL':
            return Response({
                'error': (
                    f'An RFQ can only be raised from a Purchase Order that is in '
                    f'PENDING_APPROVAL status. Current status: {po.get_status_display()}.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        # Check for existing active RFQ on this PO
        active_rfq_exists = RequestForQuotation.objects.filter(
            po=po
        ).exclude(status=RFQStatus.CANCELLED).exists()
        if active_rfq_exists:
            return Response({
                'error': (
                    'An active RFQ already exists for this Purchase Order. '
                    'Cancel the existing RFQ before raising a new one.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        if not employee:
            return Response({'error': 'Could not resolve employee snapshot for current user.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            from supplier_management.models import Supplier
            suppliers = list(Supplier.objects.filter(id__in=selected_supplier_ids))
            if len(suppliers) != len(set(selected_supplier_ids)):
                return Response({'error': 'One or more supplier IDs are invalid.'}, status=STATUS.HTTP_400_BAD_REQUEST)

            # Create RFQ linked to the PO
            rfq = RequestForQuotation(
                po=po,
                deadline=deadline,
                notes=notes,
                delivery_location=delivery_location,
                item_required_delivery_date=item_required_delivery_date,
                created_by=employee,
            )
            if terms_and_conditions_id:
                rfq.terms_and_conditions_id = terms_and_conditions_id
            rfq.save()

            rfq.selected_suppliers.set(suppliers)

            # Auto-populate RFQ line items from PO line items
            if auto_populate_lines:
                po_lines = po.line_items.all()
                for idx, po_line in enumerate(po_lines, start=1):
                    from decimal import Decimal as _D, ROUND_HALF_UP as _RHU
                    qty = _D(str(po_line.ordered_quantity)).quantize(_D('0.001'), rounding=_RHU)
                    RFQLineItem.objects.create(
                        rfq=rfq,
                        line_no=idx,
                        tagged_po_line=po_line,
                        quantity=qty,
                        description=po_line.description or '',
                    )

            # Create SupplierQuotation for each supplier
            for supplier in suppliers:
                SupplierQuotation.objects.create(
                    rfq=rfq,
                    supplier=supplier,
                    created_by=employee,
                )
                TransactionLogUtils.log(
                    transaction_type=TransactionType.QUOTATION_CREATED,
                    description=f'Supplier quotation created for {supplier.supplier_name} on RFQ {rfq.rfq_no}.',
                    request=self.request,
                    rfq=rfq,
                    purchase_order=po,
                    metadata={'supplier_name': supplier.supplier_name},
                    performed_by=employee,
                )

            AuditLogMixin().log_action(
                request=self.request,
                action='CREATE',
                instance=rfq,
                changes={'rfq_no': rfq.rfq_no, 'source': 'purchase_order'},
            )

            TransactionLogUtils.log(
                transaction_type=TransactionType.RFQ_RAISED_FROM_PO,
                description=(
                    f'RFQ {rfq.rfq_no} raised from Purchase Order {po.po_no} '
                    f'with {len(suppliers)} supplier(s).'
                ),
                request=self.request,
                rfq=rfq,
                purchase_order=po,
                raised_for_po=po.requisition,
                metadata={
                    'rfq_no': rfq.rfq_no,
                    'po_no': po.po_no,
                    'supplier_count': len(suppliers),
                    'line_items_populated': auto_populate_lines,
                },
                performed_by=employee,
            )

            rfq.refresh_from_db()
            return Response({
                'message': f'RFQ {rfq.rfq_no} raised from PO {po.po_no} successfully.',
                'data': {'id': str(rfq.id), 'rfq_no': rfq.rfq_no},
            }, status=STATUS.HTTP_201_CREATED)

        except Exception as e:
            logger.error('raise_rfq_from_po failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # â”€â”€ Publish â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @transaction.atomic
    def publish_rfq(self, instance):
        """Transition RFQ from DRAFT â†’ PUBLISHED."""
        employee = self._get_employee_snapshot()

        if instance.status != RFQStatus.DRAFT:
            return Response({
                'error': f'Only DRAFT RFQs can be published. Current status: {instance.get_status_display()}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        if not instance.rfq_line_items.exists():
            return Response(
                {'error': 'At least one RFQ line item must exist before publishing.'},
                status=STATUS.HTTP_400_BAD_REQUEST
            )

        if not instance.selected_suppliers.exists():
            return Response(
                {'error': 'At least one supplier must be selected before publishing.'},
                status=STATUS.HTTP_400_BAD_REQUEST
            )

        if instance.deadline < timezone.now().date():
            return Response(
                {'error': 'The RFQ deadline must be today or in the future.'},
                status=STATUS.HTTP_400_BAD_REQUEST
            )

        try:
            old_status = instance.status
            instance.status = RFQStatus.PUBLISHED
            instance.last_updated_by = employee
            instance.save(update_fields=['status', 'last_updated_at', 'last_updated_by'])

            AuditLogMixin().log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes={'status': {'old': old_status, 'new': RFQStatus.PUBLISHED}},
            )
            TransactionLogUtils.log(
                transaction_type=TransactionType.RFQ_PUBLISHED,
                description=f'RFQ {instance.rfq_no} published.',
                request=self.request,
                raised_for_po=instance.raised_requisition_for_po,
                rfq=instance,
                purchase_order=instance.po,
                metadata={'rfq_no': instance.rfq_no, 'status': RFQStatus.PUBLISHED},
                performed_by=employee,
            )

            return Response({
                'message': f'RFQ {instance.rfq_no} published successfully.',
                'data': {'id': str(instance.id), 'rfq_no': instance.rfq_no, 'status': instance.status},
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('publish_rfq failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # â”€â”€ Cancel â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @transaction.atomic
    def cancel_rfq(self, instance, cancellation_reason=None):
        """
        Cancel an RFQ (DRAFT or PUBLISHED â†’ CANCELLED).

        Side effects:
        - Cancels all PENDING/VIEWED SupplierQuotations for this RFQ.
        - If linked to raised_requisition_for_po and no other active RFQ remains,
          reverts raised_for_po.status â†’ PENDING.
        """
        employee = self._get_employee_snapshot()

        if instance.status == RFQStatus.CANCELLED:
            return Response({'error': 'RFQ is already cancelled.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        # Block if there's an active CS for this RFQ
        from procurement.quotation.models import SupplierQuotationComparison
        active_cs = SupplierQuotationComparison.objects.filter(
            rfq=instance,
            comparison_status__in=('DRAFT', 'PENDING_APPROVAL')
        ).exists()
        if active_cs:
            return Response({
                'error': (
                    'Cannot cancel this RFQ: an active Comparative Statement (DRAFT or '
                    'PENDING_APPROVAL) exists for it. Cancel the CS first.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            old_status = instance.status

            # Cancel PENDING/VIEWED quotations
            cancelled_sqs = instance.supplier_quotations.filter(
                quotation_status__in=('PENDING', 'VIEWED')
            )
            sq_names = list(cancelled_sqs.values_list('quotation_no', flat=True))
            cancelled_sqs.update(quotation_status='CANCELLED')

            instance.status = RFQStatus.CANCELLED
            instance.last_updated_by = employee
            instance.save(update_fields=['status', 'last_updated_at', 'last_updated_by'])

            # Revert raised_for_po.status if no other active RFQs remain
            raised_for_po = instance.raised_requisition_for_po
            if raised_for_po:
                other_active = RequestForQuotation.objects.filter(
                    raised_requisition_for_po=raised_for_po
                ).exclude(status=RFQStatus.CANCELLED).exclude(pk=instance.pk).exists()
                if not other_active:
                    raised_for_po.status = 'PENDING'
                    raised_for_po.last_updated_by = employee
                    raised_for_po.save(update_fields=['status', 'last_updated_at', 'last_updated_by'])

            AuditLogMixin().log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes={
                    'status': {'old': old_status, 'new': RFQStatus.CANCELLED},
                    'cancellation_reason': cancellation_reason,
                },
            )
            TransactionLogUtils.log(
                transaction_type=TransactionType.RFQ_CANCELLED,
                description=(
                    f'RFQ {instance.rfq_no} cancelled.'
                    + (f' Reason: {cancellation_reason}' if cancellation_reason else '')
                ),
                request=self.request,
                raised_for_po=raised_for_po,
                rfq=instance,
                purchase_order=instance.po,
                metadata={
                    'rfq_no': instance.rfq_no,
                    'cancelled_quotations': sq_names,
                    'cancellation_reason': cancellation_reason,
                },
                performed_by=employee,
            )

            return Response({
                'message': f'RFQ {instance.rfq_no} cancelled successfully.',
                'data': {'id': str(instance.id), 'rfq_no': instance.rfq_no, 'status': instance.status},
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('cancel_rfq failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # â”€â”€ Update â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @transaction.atomic
    def update_rfq(self, instance, payload):
        """Update header fields of a DRAFT RFQ. Auto-creates SupplierQuotation for new suppliers."""
        employee = self._get_employee_snapshot()

        if instance.status != RFQStatus.DRAFT:
            return Response({
                'error': f'Only DRAFT RFQs can be updated. Current status: {instance.get_status_display()}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            old_data = {
                'deadline': str(instance.deadline),
                'notes': instance.notes,
                'delivery_location': instance.delivery_location,
            }

            if 'deadline' in payload:
                instance.deadline = payload['deadline']
            if 'notes' in payload:
                instance.notes = payload['notes']
            if 'delivery_location' in payload:
                instance.delivery_location = payload['delivery_location']
            if 'item_required_delivery_date' in payload:
                instance.item_required_delivery_date = payload['item_required_delivery_date']
            if 'terms_and_conditions_id' in payload:
                instance.terms_and_conditions_id = payload['terms_and_conditions_id']

            # Handle supplier changes â€” auto-create SupplierQuotation for newly added suppliers
            if 'selected_supplier_ids' in payload:
                from supplier_management.models import Supplier
                existing_ids = set(instance.selected_suppliers.values_list('id', flat=True))
                new_ids_raw = set(payload['selected_supplier_ids'])
                new_suppliers = list(Supplier.objects.filter(id__in=new_ids_raw - existing_ids))

                instance.selected_suppliers.set(
                    list(Supplier.objects.filter(id__in=new_ids_raw))
                )

                for supplier in new_suppliers:
                    SupplierQuotation.objects.create(
                        rfq=instance,
                        supplier=supplier,
                        created_by=employee,
                    )
                    TransactionLogUtils.log(
                        transaction_type=TransactionType.QUOTATION_CREATED,
                        description=f'Supplier quotation created for {supplier.supplier_name} on RFQ {instance.rfq_no}.',
                        request=self.request,
                        raised_for_po=instance.raised_requisition_for_po,
                        rfq=instance,
                        metadata={'supplier_name': supplier.supplier_name},
                        performed_by=employee,
                    )

            instance.last_updated_by = employee
            instance.save()

            AuditLogMixin().log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes={'before': old_data},
            )

            return Response({
                'message': f'RFQ {instance.rfq_no} updated successfully.',
                'data': {'id': str(instance.id), 'rfq_no': instance.rfq_no},
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('update_rfq failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # â”€â”€ History â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def get_rfq_status_history(self, pk):
        """Return CRUDLog history + TransactionLog entries for an RFQ."""
        try:
            from audit.models import CRUDLog
            from django.contrib.contenttypes.models import ContentType
            from procurement.quotation.models import RequestForQuotation as RFQModel
            from procurement.transaction_log.models import ProcurementTransactionLog
            from procurement.transaction_log.serializers.transaction_log_serializers import TransactionLogSerializer

            rfq, error = self.get_rfq_detail(pk)
            if error:
                return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

            ct = ContentType.objects.get_for_model(RFQModel)
            crud_logs = CRUDLog.objects.filter(
                content_type=ct, object_id=str(pk)
            ).order_by('timestamp')

            history = [
                {
                    'timestamp': log.timestamp.isoformat(),
                    'action': log.action,
                    'changed_by': getattr(log, 'user_display_name', None),
                    'changes': getattr(log, 'changes', None),
                }
                for log in crud_logs
            ]

            tx_logs = ProcurementTransactionLog.objects.filter(rfq=rfq).order_by('performed_at')
            tx_serializer = TransactionLogSerializer(tx_logs, many=True)

            return Response({
                'message': 'RFQ history fetched successfully.',
                'data': {
                    'rfq_no': rfq.rfq_no,
                    'current_status': rfq.status,
                    'current_status_display': rfq.get_status_display(),
                    'crud_history': history,
                    'transaction_log': tx_serializer.data,
                }
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('get_rfq_status_history failed for pk=%s: %s', pk, e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # â”€â”€ Utility Info â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def utility_informations(self):
        try:
            company, companies = self.user_access_service_utils.get_user_company()
            return Response({
                'message': 'Utility information fetched successfully.',
                'data': {
                    'companies': [{'id': c.id, 'company_name': str(c)} for c in companies]
                }
            }, status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)



