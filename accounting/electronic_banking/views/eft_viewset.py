import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error

from accounting.bank_management.utils.request_context import get_acting_employee
from accounting.electronic_banking.models import EFTInstruction
from accounting.electronic_banking.serializers.eft_serializers import (
    EFTInstructionListSerializer, EFTInstructionDetailSerializer,
)
from accounting.electronic_banking.utils.eft_service import EFTService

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

    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        qs = EFTInstruction.objects.order_by('-created_at')
        if request.query_params.get('company'):
            qs = qs.filter(company_id=request.query_params['company'])
        if request.query_params.get('status'):
            qs = qs.filter(status=request.query_params['status'])
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(EFTInstructionListSerializer(page, many=True).data)

    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            return Response(EFTInstructionDetailSerializer(
                EFTInstruction.objects.prefetch_related('items').get(pk=pk)).data)
        except EFTInstruction.DoesNotExist:
            return Response({'error': 'EFT instruction not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['POST'], url_path='generate')
    def generate(self, request):
        try:
            inst = self._service.generate(request.data.copy(), get_acting_employee(request))
            return Response(EFTInstructionDetailSerializer(inst).data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['POST'], url_path='transmit')
    def transmit(self, request, pk=None):
        return self._do(request, pk, 'transmit')

    @action(detail=True, methods=['POST'], url_path='acknowledge')
    def acknowledge(self, request, pk=None):
        return self._do(request, pk, 'acknowledge', ref=request.data.get('settlement_ref', ''))

    @action(detail=True, methods=['POST'], url_path='settle')
    def settle(self, request, pk=None):
        try:
            inst = EFTInstruction.objects.get(pk=pk)
            self._service.settle(inst, settlement_ref=request.data.get('settlement_ref', ''),
                                 employee=get_acting_employee(request))
            return Response(EFTInstructionDetailSerializer(EFTInstruction.objects.get(pk=pk)).data)
        except EFTInstruction.DoesNotExist:
            return Response({'error': 'EFT instruction not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['POST'], url_path='reject')
    def reject(self, request, pk=None):
        return self._do(request, pk, 'reject', reason=request.data.get('reason', ''))

    def _do(self, request, pk, method, **kwargs):
        try:
            inst = EFTInstruction.objects.get(pk=pk)
            getattr(self._service, method)(inst, **kwargs)
            return Response(EFTInstructionDetailSerializer(EFTInstruction.objects.get(pk=pk)).data)
        except EFTInstruction.DoesNotExist:
            return Response({'error': 'EFT instruction not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
