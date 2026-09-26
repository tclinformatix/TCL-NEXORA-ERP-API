import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error

from accounting.bank_management.utils.request_context import get_acting_employee
from accounting.trade_finance.models import LetterOfCredit, BankGuarantee
from accounting.trade_finance.serializers.trade_finance_serializers import (
    LCListSerializer, LCDetailSerializer, BGListSerializer, BGDetailSerializer,
)
from accounting.trade_finance.utils.trade_finance_service import LCService, BGService
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.company_scope import scoped_get, scoped_queryset

logger = logging.getLogger(__name__)


class _Pager:
    pagination_class = CustomPageNumberPagination

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator


class LetterOfCreditViewSet(_Pager, viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @property
    def _service(self):
        return LCService()

    @require_hrm_permission('bank-management', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        qs = LetterOfCredit.objects.order_by('-created_at')
        if request.query_params.get('company'):
            qs = qs.filter(company_id=request.query_params['company'])
        if request.query_params.get('status'):
            qs = qs.filter(status=request.query_params['status'])
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(LCListSerializer(page, many=True).data)

    @require_hrm_permission('bank-management', 'view')
    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            return Response(LCDetailSerializer(
                scoped_queryset(request, LetterOfCredit, LetterOfCredit.objects.prefetch_related('amendments', 'shipments')).get(pk=pk)).data)
        except LetterOfCredit.DoesNotExist:
            return Response({'error': 'LC not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('bank-management', 'create')
    @action(detail=False, methods=['POST'], url_path='create')
    def create_lc(self, request):
        try:
            lc = self._service.create_lc(request.data.copy(), get_acting_employee(request))
            return Response(LCDetailSerializer(lc).data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-management', 'approve')
    @action(detail=True, methods=['POST'], url_path='approve')
    def approve(self, request, pk=None):
        return self._do(request, pk, 'approve')

    @require_hrm_permission('bank-management', 'create')
    @action(detail=True, methods=['POST'], url_path='issue')
    def issue(self, request, pk=None):
        return self._do(request, pk, 'issue', issue_date=request.data.get('issue_date'))

    @require_hrm_permission('bank-management', 'update')
    @action(detail=True, methods=['POST'], url_path='amend')
    def amend(self, request, pk=None):
        return self._do(request, pk, 'amend', payload=request.data.copy())

    @require_hrm_permission('bank-management', 'create')
    @action(detail=True, methods=['POST'], url_path='ship')
    def ship(self, request, pk=None):
        return self._do(request, pk, 'ship', payload=request.data.copy())

    @require_hrm_permission('bank-management', 'update')
    @action(detail=True, methods=['POST'], url_path='settle')
    def settle(self, request, pk=None):
        return self._do(request, pk, 'settle', settle_date=request.data.get('settle_date'))

    @require_hrm_permission('bank-management', 'update')
    @action(detail=True, methods=['POST'], url_path='close')
    def close(self, request, pk=None):
        return self._do(request, pk, 'close')

    def _do(self, request, pk, method, **kwargs):
        try:
            lc = scoped_get(request, LetterOfCredit, pk=pk)
            self._service.__getattribute__(method)(lc, employee=get_acting_employee(request), **kwargs)
            return Response(LCDetailSerializer(scoped_get(request, LetterOfCredit, pk=pk)).data)
        except LetterOfCredit.DoesNotExist:
            return Response({'error': 'LC not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)


class BankGuaranteeViewSet(_Pager, viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @property
    def _service(self):
        return BGService()

    @require_hrm_permission('bank-management', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        qs = BankGuarantee.objects.order_by('-created_at')
        if request.query_params.get('company'):
            qs = qs.filter(company_id=request.query_params['company'])
        if request.query_params.get('status'):
            qs = qs.filter(status=request.query_params['status'])
        if request.query_params.get('expiring_before'):
            qs = qs.filter(expiry_date__lte=request.query_params['expiring_before'])
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(BGListSerializer(page, many=True).data)

    @require_hrm_permission('bank-management', 'view')
    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            return Response(BGDetailSerializer(
                scoped_queryset(request, BankGuarantee, BankGuarantee.objects.prefetch_related('claims')).get(pk=pk)).data)
        except BankGuarantee.DoesNotExist:
            return Response({'error': 'Guarantee not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('bank-management', 'create')
    @action(detail=False, methods=['POST'], url_path='create')
    def create_bg(self, request):
        try:
            bg = self._service.create_bg(request.data.copy(), get_acting_employee(request))
            return Response(BGDetailSerializer(bg).data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-management', 'create')
    @action(detail=True, methods=['POST'], url_path='issue')
    def issue(self, request, pk=None):
        return self._do(request, pk, 'issue', issue_date=request.data.get('issue_date'))

    @require_hrm_permission('bank-management', 'update')
    @action(detail=True, methods=['POST'], url_path='claim')
    def claim(self, request, pk=None):
        return self._do(request, pk, 'claim', payload=request.data.copy())

    @require_hrm_permission('bank-management', 'release')
    @action(detail=True, methods=['POST'], url_path='release')
    def release(self, request, pk=None):
        return self._do(request, pk, 'release', release_date=request.data.get('release_date'))

    def _do(self, request, pk, method, **kwargs):
        try:
            bg = scoped_get(request, BankGuarantee, pk=pk)
            self._service.__getattribute__(method)(bg, employee=get_acting_employee(request), **kwargs)
            return Response(BGDetailSerializer(scoped_get(request, BankGuarantee, pk=pk)).data)
        except BankGuarantee.DoesNotExist:
            return Response({'error': 'Guarantee not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
