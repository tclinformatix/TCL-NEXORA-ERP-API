import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error

from accounting.bank_management.utils.request_context import get_acting_employee
from accounting.loan_management.models import LoanAccount
from accounting.loan_management.serializers.loan_serializers import (
    LoanListSerializer, LoanDetailSerializer,
)
from accounting.loan_management.utils.loan_service import LoanService
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.company_scope import scoped_get, scoped_queryset

logger = logging.getLogger(__name__)


class LoanViewSet(viewsets.ViewSet):
    pagination_class = CustomPageNumberPagination
    permission_classes = [IsAuthenticated]

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @property
    def _service(self):
        return LoanService()

    @require_hrm_permission('bank-management', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        qs = LoanAccount.objects.order_by('-created_at')
        if request.query_params.get('company'):
            qs = qs.filter(company_id=request.query_params['company'])
        if request.query_params.get('status'):
            qs = qs.filter(status=request.query_params['status'])
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(LoanListSerializer(page, many=True).data)

    @require_hrm_permission('bank-management', 'view')
    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            return Response(LoanDetailSerializer(
                scoped_queryset(request, LoanAccount, LoanAccount.objects.prefetch_related('schedule', 'accruals')).get(pk=pk)).data)
        except LoanAccount.DoesNotExist:
            return Response({'error': 'Loan not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('bank-management', 'create')
    @action(detail=False, methods=['POST'], url_path='create')
    def create_loan(self, request):
        try:
            loan = self._service.create_loan(request.data.copy(), get_acting_employee(request))
            return Response(LoanDetailSerializer(loan).data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-management', 'approve')
    @action(detail=True, methods=['POST'], url_path='approve')
    def approve(self, request, pk=None):
        return self._do(request, pk, 'approve')

    @require_hrm_permission('bank-management', 'create')
    @action(detail=True, methods=['POST'], url_path='disburse')
    def disburse(self, request, pk=None):
        return self._do(request, pk, 'disburse')

    @require_hrm_permission('bank-management', 'create')
    @action(detail=True, methods=['POST'], url_path='accrue')
    def accrue(self, request, pk=None):
        return self._do(request, pk, 'accrue', as_of=request.data.get('as_of'))

    @require_hrm_permission('bank-management', 'create')
    @action(detail=True, methods=['POST'], url_path='repay')
    def repay(self, request, pk=None):
        return self._do(request, pk, 'repay', amount=request.data.get('amount'),
                        pay_date=request.data.get('pay_date'))

    @require_hrm_permission('bank-management', 'create')
    @action(detail=True, methods=['POST'], url_path='set-rate')
    def set_rate(self, request, pk=None):
        return self._do(request, pk, 'set_floating_rate', new_rate=request.data.get('rate'))

    def _do(self, request, pk, method, **kwargs):
        try:
            loan = scoped_get(request, LoanAccount, pk=pk)
            self._service.__getattribute__(method)(loan, employee=get_acting_employee(request), **kwargs)
            return Response(LoanDetailSerializer(scoped_get(request, LoanAccount, pk=pk)).data)
        except LoanAccount.DoesNotExist:
            return Response({'error': 'Loan not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
