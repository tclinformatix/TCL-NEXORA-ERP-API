import logging
from django.db import transaction
from django.utils import timezone

from rest_framework.response import Response
from rest_framework import status as STATUS

from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.models import EmployeeModelSnapshot
from authentication.user_handler import UserHandler
from audit.mixins import AuditLogMixin

from procurement.quotation.models import (
    RequestForQuotation, SupplierQuotation, SupplierQuotationStatus, RFQStatus
)
from procurement.transaction_log.utils.transaction_log_utils import TransactionLogUtils
from procurement.transaction_log.models import TransactionType

logger = logging.getLogger(__name__)


class SupplierQuotationUtils:
    """Business logic for SupplierQuotation management."""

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

    def _get_quotation(self, pk):
        try:
            return SupplierQuotation.objects.select_related(
                'rfq', 'supplier', 'created_by', 'submitted_by'
            ).prefetch_related('line_items').get(pk=pk), None
        except SupplierQuotation.DoesNotExist:
            return None, 'Supplier Quotation not found.'

    # â”€â”€ Fetch & Detail â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    def fetch_quotations(self, params):
        """Return filtered queryset of SupplierQuotations."""
        qs = SupplierQuotation.objects.select_related(
            'rfq', 'supplier', 'created_by'
        ).prefetch_related('line_items')

        if params.get('rfq'):
            qs = qs.filter(rfq_id=params['rfq'])
        if params.get('supplier'):
            qs = qs.filter(supplier_id=params['supplier'])
        if params.get('status'):
            qs = qs.filter(quotation_status=params['status'])
        if params.get('date_from'):
            qs = qs.filter(created_at__date__gte=params['date_from'])
        if params.get('date_to'):
            qs = qs.filter(created_at__date__lte=params['date_to'])

        return qs.order_by('-created_at')

    def get_quotation_detail(self, pk):
        return self._get_quotation(pk)

    # â”€â”€ Mark Viewed â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @transaction.atomic
    def mark_viewed(self, instance):
        """Transition PENDING â†’ VIEWED."""
        if instance.quotation_status != SupplierQuotationStatus.PENDING:
            return Response({
                'error': f'Only PENDING quotations can be marked as viewed. Current status: {instance.get_quotation_status_display()}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee_snapshot()
        try:
            instance.quotation_status = SupplierQuotationStatus.VIEWED
            instance.last_updated_by = employee
            instance.save(update_fields=['quotation_status', 'last_updated_at', 'last_updated_by'])
            return Response({'message': f'Quotation {instance.quotation_no} marked as viewed.'}, status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # â”€â”€ Submit â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @transaction.atomic
    def submit_quotation(self, instance):
        """
        Transition PENDING/VIEWED â†’ SUBMITTED.

        Preconditions:
        - RFQ must be PUBLISHED.
        - Quotation must have at least one line item.
        - All RFQ line items must be covered by this quotation's line items.
        """
        employee = self._get_employee_snapshot()

        if instance.quotation_status not in (
            SupplierQuotationStatus.PENDING, SupplierQuotationStatus.VIEWED
        ):
            return Response({
                'error': (
                    f'Only PENDING or VIEWED quotations can be submitted. '
                    f'Current status: {instance.get_quotation_status_display()}.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        if instance.rfq.status != RFQStatus.PUBLISHED:
            return Response({
                'error': f'The linked RFQ must be PUBLISHED. Current RFQ status: {instance.rfq.get_status_display()}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        if not instance.line_items.exists():
            return Response(
                {'error': 'At least one line item must exist before submitting the quotation.'},
                status=STATUS.HTTP_400_BAD_REQUEST
            )

        # Ensure all RFQ line items are covered
        rfq_line_ids = set(
            instance.rfq.rfq_line_items.values_list('id', flat=True)
        )
        quoted_line_ids = set(
            instance.line_items.exclude(
                rfq_line_item__isnull=True
            ).values_list('rfq_line_item_id', flat=True)
        )
        missing = rfq_line_ids - quoted_line_ids
        if missing:
            return Response({
                'error': (
                    f'{len(missing)} RFQ line item(s) have not been quoted. '
                    'All items in the RFQ must be included in the quotation before submitting.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            old_status = instance.quotation_status
            instance.quotation_status = SupplierQuotationStatus.SUBMITTED
            instance.submitted_at = timezone.now()
            instance.submitted_by = employee
            instance.last_updated_by = employee
            instance.save(update_fields=[
                'quotation_status', 'submitted_at', 'submitted_by',
                'last_updated_at', 'last_updated_by'
            ])

            AuditLogMixin().log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes={'status': {'old': old_status, 'new': SupplierQuotationStatus.SUBMITTED}},
            )
            TransactionLogUtils.log(
                transaction_type=TransactionType.QUOTATION_SUBMITTED,
                description=f'Supplier quotation {instance.quotation_no} submitted by {instance.supplier.supplier_name}.',
                request=self.request,
                rfq=instance.rfq,
                supplier_quotation=instance,
                raised_for_po=instance.rfq.raised_requisition_for_po,
                purchase_order=instance.rfq.po,
                metadata={
                    'quotation_no': instance.quotation_no,
                    'supplier_name': instance.supplier.supplier_name,
                    'grand_total': str(instance.grand_total),
                },
                performed_by=employee,
            )

            return Response({
                'message': f'Quotation {instance.quotation_no} submitted successfully.',
                'data': {
                    'id': str(instance.id),
                    'quotation_no': instance.quotation_no,
                    'status': instance.quotation_status,
                    'submitted_at': instance.submitted_at.isoformat(),
                }
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('submit_quotation failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # â”€â”€ Cancel â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

    @transaction.atomic
    def cancel_quotation(self, instance):
        """Cancel a supplier quotation. Blocked if included in an active CS."""
        if instance.quotation_status == SupplierQuotationStatus.CANCELLED:
            return Response({'error': 'Quotation is already cancelled.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        # Block if included in an active Comparative Statement
        from procurement.quotation.models import SupplierQuotationComparison
        active_cs = SupplierQuotationComparison.objects.filter(
            compared_quotations=instance,
            comparison_status__in=('DRAFT', 'PENDING_APPROVAL')
        ).exists()
        if active_cs:
            return Response({
                'error': (
                    'Cannot cancel this quotation: it is included in an active Comparative Statement. '
                    'Remove it from the CS or cancel the CS first.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee_snapshot()
        try:
            old_status = instance.quotation_status
            instance.quotation_status = SupplierQuotationStatus.CANCELLED
            instance.last_updated_by = employee
            instance.save(update_fields=['quotation_status', 'last_updated_at', 'last_updated_by'])

            AuditLogMixin().log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes={'status': {'old': old_status, 'new': SupplierQuotationStatus.CANCELLED}},
            )
            TransactionLogUtils.log(
                transaction_type=TransactionType.QUOTATION_CANCELLED,
                description=f'Supplier quotation {instance.quotation_no} cancelled.',
                request=self.request,
                rfq=instance.rfq,
                supplier_quotation=instance,
                raised_for_po=instance.rfq.raised_requisition_for_po,
                metadata={'quotation_no': instance.quotation_no, 'supplier_name': instance.supplier.supplier_name},
                performed_by=employee,
            )

            return Response({
                'message': f'Quotation {instance.quotation_no} cancelled.',
            }, status=STATUS.HTTP_200_OK)

        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)



