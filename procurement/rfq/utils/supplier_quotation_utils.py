import logging
from decimal import Decimal, ROUND_HALF_UP
from django.db import transaction, DatabaseError
from django.utils import timezone
from django.utils.timezone import localtime

from rest_framework.response import Response
from rest_framework import status as STATUS
from django.core.exceptions import ValidationError
from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.models import EmployeeModelSnapshot
from authentication.user_handler import UserHandler
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name, _format_change_display
from django.db.models import Q
from procurement.quotation.models import (
    RequestForQuotation, SupplierQuotation, SupplierQuotationStatus, RFQStatus
)
from procurement.transaction_log.utils.transaction_log_utils import TransactionLogUtils
from procurement.transaction_log.models import TransactionType
from system_manager.utils.system_manager_utils import SystemManager
from snapshot.serializers import CompanyModelSnapshotListSerializer
from supplier_management.models import Supplier
from accounting.models import Currency
from procurement.terms_and_conditions.models import TermsandConditions

logger = logging.getLogger(__name__)


class SupplierQuotationUtils:
    """Business logic for SupplierQuotation management."""

    def __init__(self, request):
        self.request = request
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()
        self.user_locations = self.user_access_service_utils.get_user_location()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    def utility_information(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')

            information['status'] = dict(SupplierQuotationStatus.choices)
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                information['terms_and_conditions'] = self._get_terms_and_condition(company_id)
                information['currencies'] = self._get_currencies(company_id)
                information['rfqs'] = self._get_rfq(company_id)
                information['suppliers'] = self._get_suppliers(company_id)
    
            return information
        except Exception:
            raise

    def _get_rfq(self,company_id):
        try:
            rfqs = list(RequestForQuotation.objects.filter(raised_requisition_for_po__requisition_no__project__project_type__company__id=company_id,
                                                           raised_requisition_for_po__requisition_no__project__project_location__in=self.user_locations,
                                                           status__in=['DRAFT','PUBLISHED']).order_by('-created_at').values('id','rfq_no'))
            return rfqs
        except Exception:
            raise
    
    def _get_suppliers(self,company_id):
        try:
            suppliers = list(Supplier.objects.filter(company__id=company_id).values('id','supplier_name'))
            return suppliers
        except Exception:
            raise

    def _get_currencies(self,company_id):
        try:
            currencies = list(Currency.objects.filter(company__id=company_id).values('id','code','symbol'))
            return currencies
        except Exception:
            raise

    def _get_terms_and_condition(self,company_id):
        try:
            terms_and_conditions = list(TermsandConditions.objects.filter(company__id=company_id).order_by('-created_at').values('id','title'))
            return terms_and_conditions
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

    def _get_quotation(self, pk):
        try:
            instance = SystemManager.validate_user_access(SupplierQuotation,pk,self.user_companies,{"rfq__raised_requisition_for_po__requisition_no__project__project_type__company__in":self.user_companies})
            return instance, None
        except RequestForQuotation.DoesNotExist:
            return None, 'Supplier Quotation No Found.'

    # ── Fetch & Detail ────────────────────────────────────────────────────────────

    def fetch_quotations(self, params):
        """Return filtered queryset of SupplierQuotations."""

        if not params.get('company_id'):
            raise ValidationError("Company ID is required")
        
        company_id = params.get('company_id')
        
        qs = SupplierQuotation.objects.select_related(
            'rfq', 'supplier', 'created_by'
        ).prefetch_related('line_items').filter(rfq__raised_requisition_for_po__requisition_no__project__project_type__company__id=company_id,
                                                rfq__raised_requisition_for_po__requisition_no__project__project_location__in=self.user_locations)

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
        if params.get('search'):
            search = params.get('search')
            qs = qs.filter(Q(quotation_no__icontains=search)|
                           Q(rfq__raised_requisition_for_po__requisition_no__requisition_no__icontains=search)|
                           Q(quotation_status__icontains=search)
                           )

        return qs.order_by('-created_at')

    def get_quotation_detail(self, pk):
        return self._get_quotation(pk)

    # ── Mark Viewed ───────────────────────────────────────────────────────────────

    @transaction.atomic
    def mark_viewed(self, instance):
        """Transition PENDING → VIEWED."""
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
        
    @transaction.atomic
    def mark_as_viewed(self,instance):
        try:
            employee = self._get_employee_snapshot()
            if instance.quotation_status == SupplierQuotationStatus.PENDING:
                instance.quotation_status = SupplierQuotationStatus.VIEWED
                instance.last_updated_by = employee
                instance.save(update_fields=['quotation_status', 'last_updated_at', 'last_updated_by'])
        except Exception:
            raise

    # ── Submit ────────────────────────────────────────────────────────────────────

    @transaction.atomic
    def submit_quotation(self, instance):
        """
        Transition PENDING/VIEWED → SUBMITTED.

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

    # ── Cancel ────────────────────────────────────────────────────────────────────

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

    # ── Update Taxes ──────────────────────────────────────────────────────────────

    @transaction.atomic
    def update_taxes(self, instance, data):
        """
        Apply header-level VAT and/or AIT on the quotation subtotal.

        Accepted fields (all optional; omit to keep the current value):
          vat_percentage  – VAT % to apply on subtotal
          ait_percentage  – AIT % to apply on subtotal

        grand_total is recomputed as:
          subtotal + vat_amount - ait_amount - discount_amount
        """
        _THREE = Decimal('0.001')
        _ZERO = Decimal('0')

        vat_pct = data.get('vat_percentage')
        ait_pct = data.get('ait_percentage')
        discount = data.get('discount')

        try:
            vat_pct = Decimal(str(vat_pct)) if vat_pct is not None else instance.value_added_tax_percentage
            ait_pct = Decimal(str(ait_pct)) if ait_pct is not None else instance.advance_income_tax_percentage
            discount_amount = Decimal(str(discount)) if discount is not None else instance.discount_amount
        except Exception:
            return Response({'error': 'Invalid percentage value.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        if vat_pct < _ZERO or ait_pct < _ZERO or discount_amount < _ZERO:
            return Response({'error': 'Percentages and Discount must be non-negative.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        subtotal = _ZERO
        for line in instance.line_items.select_related(
            'rfq_line_item', 'tagged_requisition_line', 'tagged_po_line'
        ):
            qty = line.source_quantity or _ZERO
            base = (line.unit_price * qty).quantize(_THREE, rounding=ROUND_HALF_UP)
            subtotal += base

        vat_amount = (subtotal * vat_pct / Decimal('100')).quantize(_THREE, rounding=ROUND_HALF_UP)
        ait_amount = (subtotal * ait_pct / Decimal('100')).quantize(_THREE, rounding=ROUND_HALF_UP)
        grand_total = (subtotal + vat_amount - ait_amount - (discount_amount or _ZERO)).quantize(
            _THREE, rounding=ROUND_HALF_UP
        )

        employee = self._get_employee_snapshot()
        try:
            SupplierQuotation.objects.filter(pk=instance.pk).update(
                value_added_tax_percentage=vat_pct,
                value_added_tax_amount=vat_amount,
                advance_income_tax_percentage=ait_pct,
                advance_income_tax_amount=ait_amount,
                grand_total=grand_total,
                last_updated_by=employee,
            )
            return Response(
                {
                    'message': 'Taxes updated successfully.',
                    'data': {
                        'subtotal': str(subtotal),
                        'vat_percentage': str(vat_pct),
                        'vat_amount': str(vat_amount),
                        'ait_percentage': str(ait_pct),
                        'ait_amount': str(ait_amount),
                        'grand_total': str(grand_total),
                    },
                },
                status=STATUS.HTTP_200_OK,
            )
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── History ───────────────────────────────────────────────────────────────────

    def get_quotation_history(self, pk):
        """Return CRUDLog audit history for a SupplierQuotation."""
        try:
            instance = SystemManager.validate_user_access(
                SupplierQuotation, pk, self.user_companies,
                {"rfq__raised_requisition_for_po__requisition_no__project__project_type__company__in": self.user_companies}
            )
            history_queryset = CRUDLog.objects.for_object(instance).order_by('-timestamp')

            if not history_queryset.exists():
                return {
                    "quotation_id": str(instance.id),
                    "total_changes": 0,
                    "message": "No history available for this Supplier Quotation",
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
                    entry["summary"] = "Supplier Quotation created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Supplier Quotation deleted"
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

            response_data = {
                "quotation_id": str(instance.id),
                "quotation_no": instance.quotation_no,
                "rfq_no": instance.rfq.rfq_no,
                "supplier": instance.supplier.supplier_name,
                "quotation_status": instance.get_quotation_status_display(),
                "grand_total": str(instance.grand_total),
                "submitted_at": instance.submitted_at.isoformat() if instance.submitted_at else None,
                "notes": instance.notes,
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

            logger.info(f"Retrieved {len(formatted_history)} history records for Supplier Quotation {instance.quotation_no}")
            return response_data

        except SupplierQuotation.DoesNotExist:
            logger.warning(f"Supplier Quotation with ID {pk} does not exist.")
            raise ValidationError(f"Supplier Quotation with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching Supplier Quotation history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching Supplier Quotation history: {str(e)}", exc_info=True)
            raise

