"""
QC Inspection Utils
===================
Request-scoped CRUD + lifecycle utility for QC Inspection, mirroring GRNUtils.
Lifecycle actions delegate to QCInspectionService.
"""

import logging
from decimal import Decimal

from django.db import transaction
from django.core.exceptions import ValidationError

from rest_framework.response import Response
from rest_framework import status as STATUS

from authentication.user_handler import UserHandler
from audit.mixins import AuditLogMixin
from snapshot.models import EmployeeModelSnapshot
from system_manager.error_flattener import flatten_error

from inventory_management.manage_material_recieve.models import GoodsReceiptNote
from inventory_management.quality_control.models import (
    QCInspection, QCInspectionLine, QCInspectionStatus, QCInspectionType,
    QCLineDisposition,QCChecklistResultChoice
)
from inventory_management.quality_control.utils.qc_inspection_service import (
    QCInspectionService,
)
from ...manage_material_recieve.models import (GoodsReceiptNote,GoodsReceiptNoteStatus)
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from django.db.models import Q
from snapshot.serializers import CompanyModelSnapshotListSerializer
logger = logging.getLogger(__name__)

_ZERO = Decimal('0')


class QCUtils:

    def __init__(self, request):
        self.request = request
        self._service = QCInspectionService()
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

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
    
    def _utility_information(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')

            information['qc_inspection_status'] = dict(QCInspectionStatus.choices)
            information['qc_inspection_type'] = dict(QCInspectionType.choices)
            information['qc_line_disposition'] = dict(QCLineDisposition.choices)
            information['qc_check_list_result'] = dict(QCChecklistResultChoice.choices)
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                information['grn'] = list(GoodsReceiptNote.objects.filter(purchase_order__requisition__requisition_no__project__project_type__company__id=company_id,
                                                                          status=GoodsReceiptNoteStatus.APPROVED).values('id','grn_no','challan_no'))

            return information
        except Exception:
            raise

    # ── Fetch ─────────────────────────────────────────────────────────────────

    def fetch_inspections(self, params):
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        
        qs = QCInspection.objects.select_related(
            'grn__purchase_order__supplier', 'grn__warehouse',
            'inspected_by', 'created_by',
        ).filter(company__id=company_id).order_by('-created_at')

        if params.get('status'):
            qs = qs.filter(status=params['status'])
        if params.get('grn'):
            qs = qs.filter(grn_id=params['grn'])
        if params.get('date_from'):
            qs = qs.filter(created_at__date__gte=params['date_from'])
        if params.get('date_to'):
            qs = qs.filter(created_at__date__lte=params['date_to'])
        search = params.get('search')
        if search:
            qs = qs.filter(Q(qc_no__icontains=search)|
                           Q(status__icontains=search)|
                           Q(inspection_type__icontains=search))
        return qs

    def get_detail(self, pk):
        try:
            return QCInspection.objects.select_related(
                'grn__purchase_order__supplier', 'grn__warehouse',
                'inspected_by', 'approved_by', 'rejected_by',
                'created_by', 'last_updated_by',
            ).prefetch_related(
                'line_items__item', 'line_items__grn_line',
                'line_items__checklist_results',
            ).get(pk=pk), None
        except QCInspection.DoesNotExist:
            return None, 'QC Inspection not found.'

    # ── Create from GRN ───────────────────────────────────────────────────────

    @transaction.atomic
    def create_from_grn(self, payload):
        SystemManager._check_user_company_permission(self.user_companies,self.user_company.id)
        employee = self._get_employee()
        grn_id = payload.get('grn_id')
        if not grn_id:
            return Response({'error': 'grn_id is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            grn = GoodsReceiptNote.objects.select_related(
                'purchase_order__purchaser', 'warehouse',
            ).prefetch_related('line_items__po_line_item__item').get(pk=grn_id)
        except GoodsReceiptNote.DoesNotExist:
            return Response({'error': 'Goods Receipt Note not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

        try:
            qc = self._service.create_from_grn(grn, employee)
            AuditLogMixin().log_action(
                request=self.request, action='CREATE', instance=qc,
                changes={'qc_no': qc.qc_no, 'grn_no': grn.grn_no},
            )
            from inventory_management.quality_control.serializers.qc_serializers import QCDetailSerializer
            return Response({
                'message': f'QC Inspection {qc.qc_no} created.',
                'data': QCDetailSerializer(qc,context={'request':self.request}).data,
            }, status=STATUS.HTTP_201_CREATED)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('create_qc failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── Record inspection result (line dispositions) ──────────────────────────

    @transaction.atomic
    def record_inspection_result(self, qc, payload):
        """
        Record per-line accepted/rejected quantities and dispositions on a DRAFT QC.

        Payload:
            inspection_type     (FULL | SAMPLING, optional)
            overall_remarks     (str, optional)
            lines: [{line_id, inspected_quantity, accepted_quantity,
                     rejected_quantity, disposition, defect_reason,
                     price_adjustment, remarks}]
        """
        SystemManager._check_user_company_permission(self.user_companies,qc.company.id)
        if qc.status != QCInspectionStatus.DRAFT:
            return Response({
                'error': f'Only DRAFT QC inspections can be edited. Status: {qc.get_status_display()}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee()
        lines_data = payload.get('lines', [])
        if not lines_data:
            return Response({'error': 'Inspection data for at least one line is required.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            for ld in lines_data:
                line_id = ld.get('line_id')
                try:
                    line = QCInspectionLine.objects.get(pk=line_id, qc=qc)
                except QCInspectionLine.DoesNotExist:
                    return Response({'error': f'Line {line_id} not found in this QC inspection.'},
                                    status=STATUS.HTTP_404_NOT_FOUND)

                if 'inspected_quantity' in ld:
                    line.inspected_quantity = Decimal(str(ld['inspected_quantity']))
                if 'accepted_quantity' in ld:
                    line.accepted_quantity = Decimal(str(ld['accepted_quantity']))
                if 'rejected_quantity' in ld:
                    line.rejected_quantity = Decimal(str(ld['rejected_quantity']))
                if ld.get('disposition'):
                    line.disposition = ld['disposition']
                if 'defect_reason' in ld:
                    line.defect_reason = ld['defect_reason']
                if 'price_adjustment' in ld:
                    line.price_adjustment = Decimal(str(ld['price_adjustment']))
                if 'remarks' in ld:
                    line.remarks = ld['remarks']
                line.last_updated_by = employee
                line.save()

            updates = {'last_updated_by': employee}
            if payload.get('inspection_type'):
                updates['inspection_type'] = payload['inspection_type']
            if 'overall_remarks' in payload:
                updates['overall_remarks'] = payload['overall_remarks']
            inspected_by_id = payload.get('inspected_by_id')
            updates['inspected_by'] = (
                EmployeeModelSnapshot.objects.filter(pk=inspected_by_id).first()
                if inspected_by_id else employee
            )
            QCInspection.objects.filter(pk=qc.pk).update(**updates)
            AuditLogMixin().log_action(
                request=self.request,
                action='UPDATE',
                instance=qc,
                changes={
                    'qc_no': qc.qc_no,
                    'grn_no': qc.grn.grn_no if qc.grn else None,
                    'inspection_type': payload.get('inspection_type'),
                    'updated_lines': len(lines_data),
                },
            )
            return Response({'message': f'QC Inspection {qc.qc_no} updated.'})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('record_inspection_result failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── Submit for approval ───────────────────────────────────────────────────

    @transaction.atomic
    def submit_for_approval(self, qc):
        SystemManager._check_user_company_permission(self.user_companies,qc.company.id)
        employee = self._get_employee()
        try:
            self._service.submit_for_approval(qc, employee)
            return Response({'message': f'QC Inspection {qc.qc_no} submitted for approval.'})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('qc submit_for_approval failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── Reject (manual, pre-approval) ─────────────────────────────────────────

    @transaction.atomic
    def reject(self, qc, payload):
        SystemManager._check_user_company_permission(self.user_companies,qc.company.id)
        rejectable = {QCInspectionStatus.DRAFT, QCInspectionStatus.PENDING_APPROVAL}
        if qc.status not in rejectable:
            return Response({
                'error': f'QC inspection cannot be rejected from status: {qc.get_status_display()}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        reason = (payload.get('rejection_reason') or '').strip()
        if not reason:
            return Response({'error': 'rejection_reason is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        from django.utils import timezone
        employee = self._get_employee()
        QCInspection.objects.filter(pk=qc.pk).update(
            status=QCInspectionStatus.REJECTED,
            rejected_by=employee,
            rejected_at=timezone.now(),
            rejection_reason=reason,
            last_updated_by=employee,
        )
        return Response({'message': f'QC Inspection {qc.qc_no} rejected.'})
