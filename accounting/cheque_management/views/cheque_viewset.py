import logging
from decimal import Decimal

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error

from accounting.bank_management.utils.request_context import get_user_display_name

from accounting.cheque_management.models import (
    ChequeBook, Cheque, ChequeDirection, ChequeStatus, DepositSlip,
)
from accounting.cheque_management.serializers.cheque_serializers import (
    ChequeBookSerializer, ChequeLeafSerializer, ChequeListSerializer,
    ChequeDetailSerializer, DepositSlipSerializer,
)
from accounting.cheque_management.utils.cheque_book_service import ChequeBookService
from accounting.cheque_management.utils.cheque_service import ChequeService
from accounting.cheque_management.utils.deposit_slip_service import DepositSlipService

logger = logging.getLogger(__name__)


class ChequeBookViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        qs = ChequeBook.objects.select_related('bank_account').order_by('-created_at')
        if request.query_params.get('bank_account'):
            qs = qs.filter(bank_account_id=request.query_params['bank_account'])
        return Response({'results': ChequeBookSerializer(qs, many=True).data})

    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            return Response(ChequeBookSerializer(ChequeBook.objects.get(pk=pk)).data)
        except ChequeBook.DoesNotExist:
            return Response({'error': 'Cheque book not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['GET'], url_path='leaves')
    def leaves(self, request, pk=None):
        book = ChequeBook.objects.get(pk=pk)
        return Response({'results': ChequeLeafSerializer(book.leaves.all(), many=True).data})

    @action(detail=False, methods=['POST'], url_path='create')
    def create_book(self, request):
        try:
            book = ChequeBookService().create_book(request.data.copy())
            return Response(ChequeBookSerializer(book).data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['POST'], url_path='close')
    def close_book(self, request, pk=None):
        try:
            book = ChequeBookService().close_book(ChequeBook.objects.get(pk=pk))
            return Response(ChequeBookSerializer(book).data)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)


class ChequeViewSet(viewsets.ViewSet):
    pagination_class = CustomPageNumberPagination
    permission_classes = [IsAuthenticated]

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @property
    def _service(self):
        return ChequeService()

    def _ctx(self, request):
        return {'user': request.user, 'user_name': get_user_display_name(request)}

    # reads
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        qs = Cheque.objects.select_related('bank_account').order_by('-created_at')
        p = request.query_params
        if p.get('company'):
            qs = qs.filter(company_id=p['company'])
        if p.get('direction'):
            qs = qs.filter(direction=p['direction'])
        if p.get('status'):
            qs = qs.filter(status=p['status'])
        if p.get('bank_account'):
            qs = qs.filter(bank_account_id=p['bank_account'])
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(ChequeListSerializer(page, many=True).data)

    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            cheque = Cheque.objects.prefetch_related('history').get(pk=pk)
            return Response(ChequeDetailSerializer(cheque).data)
        except Cheque.DoesNotExist:
            return Response({'error': 'Cheque not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['GET'], url_path='pdc-register')
    def pdc_register(self, request):
        qs = Cheque.objects.filter(is_post_dated=True).exclude(
            status__in=[ChequeStatus.CLEARED, ChequeStatus.CANCELLED, ChequeStatus.BOUNCED]
        ).order_by('cheque_date')
        if request.query_params.get('company'):
            qs = qs.filter(company_id=request.query_params['company'])
        if request.query_params.get('direction'):
            qs = qs.filter(direction=request.query_params['direction'])
        return Response({'results': ChequeListSerializer(qs, many=True).data})

    # create
    @action(detail=False, methods=['POST'], url_path='create-issued')
    def create_issued(self, request):
        return self._create(request, ChequeDirection.ISSUED)

    @action(detail=False, methods=['POST'], url_path='create-received')
    def create_received(self, request):
        return self._create(request, ChequeDirection.RECEIVED)

    def _create(self, request, direction):
        try:
            payload = request.data.copy()
            payload['direction'] = direction
            cheque = self._service.create_cheque(payload, **self._ctx(request))
            return Response(ChequeDetailSerializer(cheque).data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # outgoing transitions
    @action(detail=True, methods=['POST'], url_path='issue')
    def issue(self, request, pk=None):
        return self._do(request, pk, 'issue')

    @action(detail=True, methods=['POST'], url_path='present')
    def present(self, request, pk=None):
        return self._do(request, pk, 'present')

    @action(detail=True, methods=['POST'], url_path='post-due-pdc')
    def post_due_pdc(self, request, pk=None):
        return self._do(request, pk, 'post_due_pdc')

    @action(detail=True, methods=['POST'], url_path='stop')
    def stop(self, request, pk=None):
        return self._do(request, pk, 'stop', reason=request.data.get('reason', ''))

    @action(detail=True, methods=['POST'], url_path='cancel')
    def cancel(self, request, pk=None):
        return self._do(request, pk, 'cancel', reason=request.data.get('reason', ''))

    # incoming transitions
    @action(detail=True, methods=['POST'], url_path='deposit')
    def deposit(self, request, pk=None):
        return self._do(request, pk, 'deposit')

    @action(detail=True, methods=['POST'], url_path='receive-post')
    def receive_post(self, request, pk=None):
        return self._do(request, pk, 'receive_post')

    # shared
    @action(detail=True, methods=['POST'], url_path='clear')
    def clear(self, request, pk=None):
        return self._do(request, pk, 'clear', clear_date=request.data.get('clear_date'))

    @action(detail=True, methods=['POST'], url_path='bounce')
    def bounce(self, request, pk=None):
        return self._do(
            request, pk, 'bounce',
            reason=request.data.get('reason', 'INSUFFICIENT_FUNDS'),
            note=request.data.get('note', ''),
            fee_amount=Decimal(str(request.data.get('fee_amount', '0'))),
        )

    def _do(self, request, pk, method, **kwargs):
        try:
            cheque = Cheque.objects.get(pk=pk)
            getattr(self._service, method)(cheque, **self._ctx(request), **kwargs)
            return Response(ChequeDetailSerializer(Cheque.objects.get(pk=pk)).data)
        except Cheque.DoesNotExist:
            return Response({'error': 'Cheque not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)


class DepositSlipViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        qs = DepositSlip.objects.order_by('-created_at')
        if request.query_params.get('company'):
            qs = qs.filter(company_id=request.query_params['company'])
        return Response({'results': DepositSlipSerializer(qs, many=True).data})

    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            return Response(DepositSlipSerializer(DepositSlip.objects.get(pk=pk)).data)
        except DepositSlip.DoesNotExist:
            return Response({'error': 'Deposit slip not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['POST'], url_path='create')
    def create_slip(self, request):
        try:
            slip = DepositSlipService().create_slip(
                request.data.copy(), user=request.user, user_name=get_user_display_name(request))
            return Response(DepositSlipSerializer(slip).data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['POST'], url_path='add-cheques')
    def add_cheques(self, request, pk=None):
        try:
            slip = DepositSlip.objects.get(pk=pk)
            DepositSlipService().add_cheques(
                slip, request.data.get('cheques', []), user=request.user,
                user_name=get_user_display_name(request))
            return Response(DepositSlipSerializer(slip).data)
        except DepositSlip.DoesNotExist:
            return Response({'error': 'Deposit slip not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
