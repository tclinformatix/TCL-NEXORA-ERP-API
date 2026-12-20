import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from django.core.exceptions import ValidationError

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from django.db.models import Q
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

from accounting.receipt_management.models import Receipt, ReceiptMethod, ReceiptStatus, ReceiptType
from accounting.bank_management.views.bank_master_viewset import utils_response
from accounting.cheque_management.models import Cheque, ChequeDirection, ChequeStatus
from cost_center.models import CostCenter
from system_manager.utils.metadata_builder import MetadataBuilder
from accounting.receipt_management.serializers.receipt_serializers import (
    ReceiptListSerializer, ReceiptDetailSerializer,
)
from accounting.receipt_management.utils.receipt_service import ReceiptService
from accounting.bank_management.utils.request_context import get_acting_employee

logger = logging.getLogger(__name__)


class ReceiptViewSet(viewsets.ViewSet):
    pagination_class = CustomPageNumberPagination

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @property
    def _service(self):
        return ReceiptService()

    @property
    def _user_companies(self):
        """Companies this user may act in (all of them, for a superuser)."""
        _, user_companies = UserAccessServiceUtils(self.request).get_user_company()
        return user_companies

    def _get_receipt(self, pk):
        """Fetch a receipt scoped to the caller's companies.

        Receipt approval has no signatory-engine gate (unlike Payment), so this and the
        permission decorator are the only things standing between a user and another
        company's AR cash.

        Deliberately NOT using SystemManager.validate_user_access(): that helper raises
        on a cross-company hit and then swallows its own exception, falling back to an
        unscoped `filter(pk=pk)` — so it hands back the very record it just refused.
        """
        receipt = Receipt.objects.filter(pk=pk, company__in=self._user_companies).first()
        if not receipt:
            raise ValidationError('Receipt not found, or not accessible for your company.')
        return receipt

    # ── reads ──────────────────────────────────────────────────────────────

    @require_hrm_permission('receipt-management', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utils(self, request):
        """
        ``?static=true`` -> status / type / method choices and ``companies``; every other
        flag -> that list for ``company_id``, paged and searched with ``<key>_search``.
        """
        def build():
            builder = MetadataBuilder(request)
            if builder.wants('static'):
                builder.add_choices('receipt_statuses', ReceiptStatus.choices)
                builder.add_choices('receipt_types', ReceiptType.choices)
                builder.add_choices('receipt_methods', ReceiptMethod.choices)
                builder.add_companies(self._user_companies)
            if builder.wants('bank_accounts'):
                builder.require_accessible_company()
                builder.add_bank_accounts_with_bank()
            if builder.wants('accounts'):
                builder.require_accessible_company()
                builder.add_posting_accounts('accounts', postable_only=True)
            if builder.wants('cost_centers'):
                company_id = builder.require_accessible_company()
                # ``company`` is nullable on a centre; its type always carries one.
                builder.add_list('cost_centers',
                                 CostCenter.objects.filter(Q(company__id=company_id)
                                                           | Q(company__isnull=True, cost_center_type__company__id=company_id),
                                                           is_active=True).order_by('cost_center_name', 'id'),
                                 ['id', 'cost_center_name', 'short_name'], ['cost_center_name', 'short_name'])
            if builder.wants('subsidiary_entities'):
                builder.require_accessible_company()
                builder.add_subsidiary_entities()
            if builder.wants('cheques'):
                # Cheques received from a payer that can still bring the money in.
                builder.add_list('cheques',
                                 Cheque.objects.filter(company__id=builder.require_accessible_company(),
                                                       direction=ChequeDirection.RECEIVED)
                                 .exclude(status__in=[ChequeStatus.CANCELLED, ChequeStatus.BOUNCED])
                                 .order_by('-cheque_date', 'id'),
                                 ['id', 'cheque_number', 'drawer_name', 'amount', 'cheque_date', 'status'],
                                 ['cheque_number', 'drawer_name'])
            return builder.build()
        return utils_response(build)

    @require_hrm_permission('receipt-management', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        # Scope first, then let the client narrow within what they may already see.
        qs = Receipt.objects.select_related(
            'bank_account', 'bank_account__bank', 'currency', 'payer_subsidiary_entity', 'payer_employee'
        ).filter(company__in=self._user_companies).order_by('-created_at')
        p = request.query_params
        if p.get('company'):
            qs = qs.filter(company_id=p['company'])
        if p.get('status'):
            qs = qs.filter(status=p['status'])
        if p.get('receipt_type'):
            qs = qs.filter(receipt_type=p['receipt_type'])
        if p.get('bank_account'):
            qs = qs.filter(bank_account_id=p['bank_account'])
        if p.get('date_from'):
            qs = qs.filter(receipt_date__gte=p['date_from'])
        if p.get('date_to'):
            qs = qs.filter(receipt_date__lte=p['date_to'])
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(ReceiptListSerializer(page, many=True).data)

    @require_hrm_permission('receipt-management', 'view')
    @action(detail=True, methods=['GET'], url_path='get', permission_classes=[IsAuthenticated])
    def get_one(self, request, pk=None):
        try:
            receipt = self._get_receipt(pk)
            return Response(ReceiptDetailSerializer(receipt, context={'request': request}).data)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_404_NOT_FOUND)

    # ── lifecycle ──────────────────────────────────────────────────────────
    @require_hrm_permission('receipt-management', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_receipt(self, request):
        try:
            receipt = self._service.create_receipt(request.data.copy(), get_acting_employee(request))
            return Response(ReceiptDetailSerializer(receipt, context={'request': request}).data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('receipt-management', 'allocate')
    @action(detail=True, methods=['POST'], url_path='allocate', permission_classes=[IsAuthenticated])
    def allocate(self, request, pk=None):
        try:
            receipt = self._get_receipt(pk)
            self._service.add_allocation(receipt, request.data.copy(), get_acting_employee(request))
            return Response(ReceiptDetailSerializer(self._get_receipt(pk), context={'request': request}).data)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('receipt-management', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit', permission_classes=[IsAuthenticated])
    def submit(self, request, pk=None):
        return self._transition(request, pk, 'submit')

    @require_hrm_permission('receipt-management', 'approve')
    @action(detail=True, methods=['POST'], url_path='approve', permission_classes=[IsAuthenticated])
    def approve(self, request, pk=None):
        return self._transition(request, pk, 'approve')

    @require_hrm_permission('receipt-management', 'post')
    @action(detail=True, methods=['POST'], url_path='post', permission_classes=[IsAuthenticated])
    def post_receipt(self, request, pk=None):
        return self._transition(request, pk, 'post')

    @require_hrm_permission('receipt-management', 'reject')
    @action(detail=True, methods=['POST'], url_path='reject', permission_classes=[IsAuthenticated])
    def reject(self, request, pk=None):
        return self._transition(request, pk, 'reject', reason=request.data.get('rejection_reason', ''))

    @require_hrm_permission('receipt-management', 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel', permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        return self._transition(request, pk, 'cancel', reason=request.data.get('reason', ''))

    @require_hrm_permission('receipt-management', 'reverse')
    @action(detail=True, methods=['POST'], url_path='reverse', permission_classes=[IsAuthenticated])
    def reverse(self, request, pk=None):
        try:
            receipt = self._get_receipt(pk)
            reversal_date = request.data.get('reversal_date') or receipt.receipt_date
            self._service.reverse(receipt, reversal_date, reason=request.data.get('reason', ''),
                                  employee=get_acting_employee(request))
            return Response(ReceiptDetailSerializer(self._get_receipt(pk), context={'request': request}).data)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    def _transition(self, request, pk, method, **kwargs):
        try:
            receipt = self._get_receipt(pk)
            if method == 'submit':
                kwargs['request'] = request   # starts the signatory chain when the company has one
            getattr(self._service, method)(receipt, employee=get_acting_employee(request), **kwargs)
            return Response(ReceiptDetailSerializer(self._get_receipt(pk), context={'request': request}).data)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
