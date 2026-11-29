from system_manager.utils.metadata_builder import MetadataBuilder
"""
Debit Note Request Utils
========================
Request-scoped read + lifecycle utility for ProcurementDebitNote, mirroring the
GRN / QC utils. Debit Notes are system-created from QC; manual actions here are
limited to listing, detail, submit-for-approval and reject.
"""

import logging

from django.db import transaction
from django.core.exceptions import ValidationError

from rest_framework.response import Response
from rest_framework import status as STATUS

from authentication.user_handler import UserHandler
from snapshot.models import EmployeeModelSnapshot
from system_manager.error_flattener import flatten_error

from procurement.purchase_debit_note.models import ProcurementDebitNote, DebitNoteStatus,DebitNoteReasonType
from procurement.purchase_debit_note.utils.debit_note_service import DebitNoteService
from django.db.models import Q
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.serializers import CompanyModelSnapshotListSerializer
from inventory_management.manage_material_recieve.models import GoodsReceiptNote
from supplier_management.models import Supplier

logger = logging.getLogger(__name__)


class DebitNoteRequestUtils:

    def __init__(self, request):
        self.request = request
        self._service = DebitNoteService()
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def utility_information(self):
        """MetadataBuilder contract: ``?static=true`` / ``?grn=true`` / ``?suppliers=true``."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_companies(self.user_companies)
            builder.add_choices('debit_note_reason_type', DebitNoteReasonType.choices)
            builder.add_choices('debit_note_status', DebitNoteStatus.choices)
        if builder.wants('grn'):
            from inventory_management.manage_material_recieve.utils.grn_creation_service import GRNCreationService
            builder.add_list('grn',
                             GoodsReceiptNote.objects.filter(GRNCreationService.company_po_grns_q(builder.require_company())).order_by('-created_at'),
                             ['id', 'grn_no', 'challan_no'], ['grn_no', 'challan_no'])
        if builder.wants('suppliers'):
            builder.add_list('suppliers', Supplier.objects.filter(company__id=builder.require_company()).order_by('supplier_name'),
                             ['id', 'supplier_name'], ['supplier_name', 'vendor_code'])
        return builder.build()

    def _get_employee(self):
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

    def fetch_debit_notes(self, params):
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        qs = ProcurementDebitNote.objects.select_related(
            'grn', 'qc_inspection', 'supplier', 'purchase_order',
        ).filter(company__id=company_id).order_by('-created_at')
        if params.get('status'):
            qs = qs.filter(status=params['status'])
        if params.get('grn'):
            qs = qs.filter(grn_id=params['grn'])
        if params.get('supplier'):
            qs = qs.filter(supplier_id=params['supplier'])
        if params.get('reason_type'):
            qs = qs.filter(reason_type=params['reason_type'])
        search = params.get('search')
        if search:
            qs = qs.filter(
                Q(debit_note_no__icontains=search)|
                Q(reason_type__icontains=search)|
                Q(status__icontains=search)
            )
        return qs

    def get_detail(self, pk):
        try:
            return ProcurementDebitNote.objects.select_related(
                'grn', 'qc_inspection', 'supplier', 'purchase_order',
                'journal_entry', 'ap_account', 'currency',
            ).prefetch_related('line_items__item').get(pk=pk), None
        except ProcurementDebitNote.DoesNotExist:
            return None, 'Debit Note not found.'

    @transaction.atomic
    def submit_for_approval(self, debit_note):
        employee = self._get_employee()
        try:
            self._service.submit_for_approval(debit_note, employee)
            return Response({'message': f'Debit Note {debit_note.debit_note_no} submitted for approval.'})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('debit note submit_for_approval failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def reject(self, debit_note, payload):
        rejectable = {DebitNoteStatus.DRAFT, DebitNoteStatus.PENDING_APPROVAL}
        if debit_note.status not in rejectable:
            return Response({
                'error': f'Debit Note cannot be rejected from status: {debit_note.get_status_display()}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)
        reason = (payload.get('rejection_reason') or '').strip()
        if not reason:
            return Response({'error': 'rejection_reason is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        from django.utils import timezone
        employee = self._get_employee()
        ProcurementDebitNote.objects.filter(pk=debit_note.pk).update(
            status=DebitNoteStatus.REJECTED,
            rejected_at=timezone.now(),
            rejection_reason=reason,
            last_updated_by=employee,
        )
        return Response({'message': f'Debit Note {debit_note.debit_note_no} rejected.'})
