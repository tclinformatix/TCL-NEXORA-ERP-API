import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from snapshot.models import CompanyModelSnapShot

from accounting.bank_management.models import BankAccount
from accounting.bank_management.utils.request_context import get_acting_employee
from accounting.cash_management.models import RestrictedCashTag
from accounting.cash_management.utils.cash_position_service import CashPositionService

logger = logging.getLogger(__name__)


class CashManagementViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @property
    def _service(self):
        return CashPositionService()

    @action(detail=False, methods=['GET'], url_path='bank-position')
    def bank_position(self, request):
        try:
            acc = BankAccount.objects.get(pk=request.query_params['bank_account'])
            return Response(self._service.bank_position(acc, request.query_params.get('as_of')))
        except BankAccount.DoesNotExist:
            return Response({'error': 'Bank account not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['GET'], url_path='company-position')
    def company_position(self, request):
        try:
            company = CompanyModelSnapShot.objects.get(pk=request.query_params['company'])
            return Response(self._service.company_position(company, request.query_params.get('as_of')))
        except CompanyModelSnapShot.DoesNotExist:
            return Response({'error': 'Company not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['GET'], url_path='group-position')
    def group_position(self, request):
        ids = [x for x in request.query_params.get('companies', '').split(',') if x]
        companies = list(CompanyModelSnapShot.objects.filter(pk__in=ids)) if ids \
            else list(CompanyModelSnapShot.objects.all())
        return Response(self._service.group_position(companies, request.query_params.get('as_of')))

    @action(detail=False, methods=['GET'], url_path='concentration')
    def concentration(self, request):
        try:
            company = CompanyModelSnapShot.objects.get(pk=request.query_params['company'])
            return Response({'results': self._service.concentration(company, request.query_params.get('as_of'))})
        except CompanyModelSnapShot.DoesNotExist:
            return Response({'error': 'Company not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['POST'], url_path='restrict')
    def restrict(self, request):
        try:
            acc = BankAccount.objects.get(pk=request.data['bank_account'])
            tag = RestrictedCashTag.objects.create(
                bank_account=acc, reason=request.data.get('reason', ''),
                amount=request.data['amount'], release_date=request.data.get('release_date'),
                created_by=get_acting_employee(request))
            return Response({'id': str(tag.pk), 'message': 'Restricted cash tag created.'},
                            status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['POST'], url_path='release-restriction')
    def release_restriction(self, request, pk=None):
        try:
            tag = RestrictedCashTag.objects.get(pk=pk)
            tag.is_active = False
            tag.save(update_fields=['is_active'])
            return Response({'message': 'Restriction released.'})
        except RestrictedCashTag.DoesNotExist:
            return Response({'error': 'Tag not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
