import logging

from django.db import DatabaseError
from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from audit.utils import get_model_class_history
from audit.mixins import AuditLogMixin

from accounting.bank_management.models import BankTransaction
from accounting.bank_management.serializers.bank_serializers import (
    BankTransactionListSerializer, BankTransactionDetailSerializer,
)
from accounting.bank_management.utils.bank_transaction_service import BankTransactionService
from accounting.bank_management.utils.request_context import get_acting_employee
from accounting.bank_management.utils.history_service import BankHistoryService
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.company_scope import scoped_get, scoped_queryset

logger = logging.getLogger(__name__)


class BankTransactionViewSet(viewsets.ViewSet):
    pagination_class = CustomPageNumberPagination
    permission_classes = [IsAuthenticated]

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @property
    def user_companies(self):
        return self.user_access_service_utils.get_user_company()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    @property
    def _service(self):
        return BankTransactionService()

    # ── reads ─────────────────────────────────────────────────────────────────
    @require_hrm_permission('bank-statements', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        qs = BankTransaction.objects.select_related('bank_account', 'currency').order_by('-txn_date', '-created_at')
        p = request.query_params
        if p.get('bank_account'):
            qs = qs.filter(bank_account_id=p['bank_account'])
        if p.get('company'):
            qs = qs.filter(company_id=p['company'])
        if p.get('txn_type'):
            qs = qs.filter(txn_type=p['txn_type'])
        if p.get('status'):
            qs = qs.filter(status=p['status'])
        if p.get('date_from'):
            qs = qs.filter(txn_date__gte=p['date_from'])
        if p.get('date_to'):
            qs = qs.filter(txn_date__lte=p['date_to'])
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(BankTransactionListSerializer(page, many=True).data)

    @require_hrm_permission('bank-statements', 'view')
    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            txn = scoped_queryset(request, BankTransaction, BankTransaction.objects.prefetch_related('status_history')).get(pk=pk)
            return Response(BankTransactionDetailSerializer(txn).data)
        except BankTransaction.DoesNotExist:
            return Response({'error': 'Transaction not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    # ── lifecycle ─────────────────────────────────────────────────────────────
    @require_hrm_permission('bank-statements', 'create')
    @action(detail=False, methods=['POST'], url_path='create-draft')
    def create_draft(self, request):
        try:
            txn = self._service.create_draft(request.data.copy(), get_acting_employee(request))
            AuditLogMixin().log_action(
                request=request,
                action='CREATE',
                instance=txn,
                changes={'txn_no': txn.txn_no, 'txn_type': txn.txn_type, 'amount': str(txn.amount)},
            )
            return Response(BankTransactionDetailSerializer(txn).data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-statements', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit')
    def submit(self, request, pk=None):
        return self._transition(request, pk, 'submit')

    @require_hrm_permission('bank-statements', 'post')
    @action(detail=True, methods=['POST'], url_path='post')
    def post_txn(self, request, pk=None):
        return self._transition(request, pk, 'post')

    @require_hrm_permission('bank-statements', 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel')
    def cancel(self, request, pk=None):
        return self._transition(request, pk, 'cancel', reason=request.data.get('reason', ''))

    @require_hrm_permission('bank-statements', 'reverse')
    @action(detail=True, methods=['POST'], url_path='reverse')
    def reverse(self, request, pk=None):
        try:
            txn = scoped_get(request, BankTransaction, pk=pk)
            reversal_date = request.data.get('reversal_date') or txn.txn_date
            mirror = self._service.reverse(
                txn, reversal_date, reason=request.data.get('reason', ''),
                employee=get_acting_employee(request))
            AuditLogMixin().log_action(
                request=request,
                action='UPDATE',
                instance=txn,
                changes={'status': {'old': 'POSTED', 'new': 'REVERSED'},
                         'reason': request.data.get('reason', '')},
            )
            AuditLogMixin().log_action(
                request=request,
                action='CREATE',
                instance=mirror,
                changes={'txn_no': mirror.txn_no, 'reversal_of': str(txn.pk)},
            )
            return Response({'message': 'Transaction reversed.',
                             'reversal_txn': BankTransactionDetailSerializer(mirror).data})
        except BankTransaction.DoesNotExist:
            return Response({'error': 'Transaction not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-statements', 'create')
    @action(detail=False, methods=['POST'], url_path='create-transfer')
    def create_transfer(self, request):
        try:
            pair = self._service.create_transfer(request.data.copy(), get_acting_employee(request))
            for txn in (pair.out_txn, pair.in_txn):
                AuditLogMixin().log_action(
                    request=request,
                    action='CREATE',
                    instance=txn,
                    changes={'txn_no': txn.txn_no, 'txn_type': txn.txn_type, 'amount': str(txn.amount)},
                )
            return Response({
                'message': 'Transfer posted.',
                'out_txn': BankTransactionDetailSerializer(pair.out_txn).data,
                'in_txn': BankTransactionDetailSerializer(pair.in_txn).data,
            }, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    def _transition(self, request, pk, method, **kwargs):
        try:
            txn = scoped_get(request, BankTransaction, pk=pk)
            from_status = txn.status
            getattr(self._service, method)(txn, employee=get_acting_employee(request), **kwargs)
            txn.refresh_from_db()
            AuditLogMixin().log_action(
                request=request,
                action='UPDATE',
                instance=txn,
                changes={'status': {'old': from_status, 'new': txn.status}},
            )
            return Response(BankTransactionDetailSerializer(txn).data)
        except BankTransaction.DoesNotExist:
            return Response({'error': 'Transaction not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── history ──────────────────────────────────────────────────────────────
    @require_hrm_permission('bank-statements', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-bank-transaction-history')
    def get_history(self, request, pk=None):
        """Return CRUDLog audit history for a Bank Transaction."""
        try:
            history = BankHistoryService().get_bank_transaction_history(pk, self.user_companies)
            return Response(history, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get_history (BankTransaction): {message}", exc_info=True)
            return Response(
                {'error': f'An unexpected error occurred while fetching Bank Transaction history. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('bank-statements', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-bank-transaction-model-history')
    def get_model_history(self, request):
        try:
            model_history = get_model_class_history(model_class=BankTransaction,request=request)
            return Response(model_history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get Bank Transaction model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Bank Transaction model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get Bank Transaction model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
