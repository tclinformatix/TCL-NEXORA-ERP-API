import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error

from accounting.bank_management.utils.request_context import get_acting_employee
from accounting.treasury_management.models import TreasuryInstrument
from accounting.treasury_management.serializers.treasury_serializers import (
    TreasuryInstrumentListSerializer, TreasuryInstrumentDetailSerializer,
)
from accounting.treasury_management.utils.treasury_service import TreasuryService
from permission_manager.decorators import require_hrm_permission

logger = logging.getLogger(__name__)


class TreasuryInstrumentViewSet(viewsets.ViewSet):
    pagination_class = CustomPageNumberPagination
    permission_classes = [IsAuthenticated]

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @property
    def _service(self):
        return TreasuryService()

    @require_hrm_permission('bank-management', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        qs = TreasuryInstrument.objects.order_by('-created_at')
        if request.query_params.get('company'):
            qs = qs.filter(company_id=request.query_params['company'])
        if request.query_params.get('status'):
            qs = qs.filter(status=request.query_params['status'])
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(TreasuryInstrumentListSerializer(page, many=True).data)

    @require_hrm_permission('bank-management', 'view')
    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            return Response(TreasuryInstrumentDetailSerializer(
                TreasuryInstrument.objects.prefetch_related('accruals').get(pk=pk)).data)
        except TreasuryInstrument.DoesNotExist:
            return Response({'error': 'Instrument not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('bank-management', 'create')
    @action(detail=False, methods=['POST'], url_path='create')
    def create_instrument(self, request):
        try:
            inst = self._service.create_instrument(request.data.copy(), get_acting_employee(request))
            return Response(TreasuryInstrumentDetailSerializer(inst).data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-management', 'create')
    @action(detail=True, methods=['POST'], url_path='place')
    def place(self, request, pk=None):
        return self._do(request, pk, 'place')

    @require_hrm_permission('bank-management', 'create')
    @action(detail=True, methods=['POST'], url_path='accrue')
    def accrue(self, request, pk=None):
        return self._do(request, pk, 'accrue', as_of=request.data.get('as_of'))

    @require_hrm_permission('bank-management', 'create')
    @action(detail=True, methods=['POST'], url_path='mature')
    def mature(self, request, pk=None):
        return self._do(request, pk, 'mature')

    def _do(self, request, pk, method, **kwargs):
        try:
            inst = TreasuryInstrument.objects.get(pk=pk)
            self._service.__getattribute__(method)(inst, employee=get_acting_employee(request), **kwargs)
            return Response(TreasuryInstrumentDetailSerializer(TreasuryInstrument.objects.get(pk=pk)).data)
        except TreasuryInstrument.DoesNotExist:
            return Response({'error': 'Instrument not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
