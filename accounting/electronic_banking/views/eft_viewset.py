import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error

from django.db import DatabaseError
from django.db.models import Q,F

from accounting.bank_management.utils.request_context import get_acting_employee
from accounting.electronic_banking.models import EFTInstruction, EFTChannel, EFTStatus,EFTFileFormat
from accounting.electronic_banking.serializers.eft_serializers import (
    EFTInstructionListSerializer, EFTInstructionDetailSerializer,
)
from accounting.bank_management.models import (BankAccount)
from accounting.electronic_banking.utils.eft_service import EFTService
from accounting.payment_management.models import Payment, PaymentStatus
from accounting.electronic_banking.utils.history_service import EFTHistoryService
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.metadata_builder import MetadataBuilder
from accounting.bank_management.views.bank_master_viewset import utils_response
from snapshot.serializers import CompanyModelSnapshotListSerializer
from audit.mixins import AuditLogMixin
from audit.utils import get_model_class_history
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.company_scope import company_accessible, scoped_get, scoped_queryset

logger = logging.getLogger(__name__)


class EFTInstructionViewSet(viewsets.ViewSet):
    pagination_class = CustomPageNumberPagination
    permission_classes = [IsAuthenticated]

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @property
    def _service(self):
        return EFTService()
    
    @property
    def user_companies(self):
        return self.user_access_service_utils.get_user_company()[1]
    
    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    @require_hrm_permission('electronic-banking', 'view')
    @action(detail=False, methods=['GET'], url_path='utils')
    def utils(self, request):
        def build():
            builder = MetadataBuilder(request)
            if builder.wants('static'):
                builder.add_choices('eft_status', EFTStatus.choices)
                builder.add_choices('channels', EFTChannel.choices)
                builder.add_choices('format', EFTFileFormat.choices)
                builder.add_companies(self.user_companies)
            if builder.wants('bank_accounts'):
                builder.require_accessible_company()
                builder.add_bank_accounts_with_bank()
            if builder.wants('payments'):
                # Only the statuses an EFT file accepts (see EFTService).
                builder.add_list('payments',
                                 Payment.objects.filter(company__id=builder.require_accessible_company(),
                                                        status__in=[PaymentStatus.APPROVED, PaymentStatus.RELEASED,
                                                                    PaymentStatus.POSTED])
                                 .order_by('-payment_no', 'id'),
                                 ['id', 'payment_no', 'payee_name', 'amount', 'payment_method', 'status'],
                                 ['payment_no', 'payee_name'])
            return builder.build()
        return utils_response(build)

    @require_hrm_permission('electronic-banking', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response({'error':'Company ID is required'},status=STATUS.HTTP_400_BAD_REQUEST)
        if not company_accessible(request, company_id):
            return Response({'error': 'You do not have access to this company.'},
                            status=STATUS.HTTP_403_FORBIDDEN)
        qs = EFTInstruction.objects.filter(company__id=company_id).order_by('-created_at')
        if request.query_params.get('status'):
            qs = qs.filter(status=request.query_params['status'])
        search = request.query_params.get('search')
        if search:
            qs = qs.filter(Q(file_ref__icontains=search)|
                           Q(settlement_ref__icontains=search)|
                           Q(channel__icontains=search))
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(EFTInstructionListSerializer(page, many=True).data)

    @require_hrm_permission('electronic-banking', 'view')
    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            return Response(EFTInstructionDetailSerializer(
                scoped_queryset(request, EFTInstruction, EFTInstruction.objects.prefetch_related('items')).get(pk=pk)).data)
        except EFTInstruction.DoesNotExist:
            return Response({'error': 'EFT instruction not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('electronic-banking', 'generate')
    @action(detail=False, methods=['POST'], url_path='generate')
    def generate(self, request):
        try:
            inst = self._service.generate(request.data.copy(), get_acting_employee(request))
            AuditLogMixin().log_action(
                request=request,
                action='GENERATE',
                instance=inst,
                changes={'file_ref': inst.file_ref, 'channel': inst.channel, 'status': inst.status},
            )
            return Response(EFTInstructionDetailSerializer(inst).data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('electronic-banking', 'update')
    @action(detail=True, methods=['POST'], url_path='transmit')
    def transmit(self, request, pk=None):
        return self._do(request, pk, 'transmit', audit_action='UPDATE')

    @require_hrm_permission('electronic-banking', 'update')
    @action(detail=True, methods=['POST'], url_path='acknowledge')
    def acknowledge(self, request, pk=None):
        return self._do(request, pk, 'acknowledge', audit_action='UPDATE',
                        ref=request.data.get('settlement_ref', ''))

    @require_hrm_permission('electronic-banking', 'update')
    @action(detail=True, methods=['POST'], url_path='settle')
    def settle(self, request, pk=None):
        try:
            inst = scoped_get(request, EFTInstruction, pk=pk)
            old_status = inst.status
            self._service.settle(inst, settlement_ref=request.data.get('settlement_ref', ''),
                                 employee=get_acting_employee(request))
            inst.refresh_from_db()
            AuditLogMixin().log_action(
                request=request,
                action='UPDATE',
                instance=inst,
                changes={'status': {'old': old_status, 'new': inst.status}},
                operation='Settled EFT Instruction',
            )
            return Response(EFTInstructionDetailSerializer(inst).data)
        except EFTInstruction.DoesNotExist:
            return Response({'error': 'EFT instruction not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('electronic-banking', 'reject')
    @action(detail=True, methods=['POST'], url_path='reject')
    def reject(self, request, pk=None):
        return self._do(request, pk, 'reject', audit_action='REJECT',
                        reason=request.data.get('reason', ''))

    def _do(self, request, pk, method, audit_action='UPDATE', **kwargs):
        try:
            inst = scoped_get(request, EFTInstruction, pk=pk)
            old_status = inst.status
            getattr(self._service, method)(inst, **kwargs)
            inst.refresh_from_db()
            AuditLogMixin().log_action(
                request=request,
                action=audit_action,
                instance=inst,
                changes={'status': {'old': old_status, 'new': inst.status}},
                operation=f'{method.capitalize()} EFT Instruction',
            )
            return Response(EFTInstructionDetailSerializer(inst).data)
        except EFTInstruction.DoesNotExist:
            return Response({'error': 'EFT instruction not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── history ──────────────────────────────────────────────────────────────
    @require_hrm_permission('electronic-banking', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-eft-history')
    def get_history(self, request, pk=None):
        """Return CRUDLog audit history for an EFT Instruction."""
        try:
            history = EFTHistoryService().get_eft_history(pk, self.user_companies)
            return Response(history, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get_history (EFTInstruction): {message}", exc_info=True)
            return Response(
                {'error': f'An unexpected error occurred while fetching EFT Instruction history. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('electronic-banking', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-eft-model-history')
    def get_model_history(self, request):
        try:
            model_history = get_model_class_history(model_class=EFTInstruction,request=request)
            return Response(model_history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get EFT Instruction model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching EFT Instruction model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get EFT Instruction model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
