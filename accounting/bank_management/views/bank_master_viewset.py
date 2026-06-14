import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from django.core.exceptions import ValidationError
from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error
from django.db.models import Q
from accounting.bank_management.models import (
    Bank, BankBranch, BankAccount, TreasuryAccountingConfig,
    BankStatus,BankAccountStatus
)
from accounting.bank_management.serializers.bank_serializers import (
    BankSerializer, BankBranchSerializer, BankAccountListSerializer,
    BankAccountDetailSerializer, BankAccountCreateSerializer,
    BankAccountStatusHistorySerializer, TreasuryAccountingConfigSerializer,
)
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from accounting.bank_management.utils.bank_account_service import BankAccountService
from accounting.bank_management.utils.request_context import get_acting_employee
from snapshot.serializers import CompanyModelSnapshotListSerializer
logger = logging.getLogger(__name__)


class BankViewSet(viewsets.ViewSet):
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
    
    @action(detail=False, methods=['GET'], url_path='utils')
    def utils(self,request):
        information = {}
        company_id = request.query_params.get('company_id')

        information['status'] = dict(BankStatus.choices)
        information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
        if company_id:
            information['banks'] = list(Bank.objects.filter(company__id=company_id).values('id','name'))

        return Response(information,status=STATUS.HTTP_200_OK)

    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        qs = Bank.objects.select_related('company').order_by('-created_at')
        company = request.query_params.get('company_id')
        if not company:
            return Response({'error':"Company ID is required"},status=STATUS.HTTP_400_BAD_REQUEST)
        if company:
            qs = qs.filter(company__id=company)
        if request.query_params.get('status'):
            qs = qs.filter(status=request.query_params['status'])
        search = request.query_params.get('search',None)
        if search:
            qs = qs.filter(Q(name__icontains=search)|
                           Q(short_name__icontains=search)|
                           Q(country__icontains=search)|
                           Q(status__icontains=search))
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(BankSerializer(page, many=True).data)

    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            return Response(BankSerializer(Bank.objects.get(pk=pk)).data)
        except Bank.DoesNotExist:
            return Response({'error': 'Bank not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['POST'], url_path='create')
    def create_bank(self, request):
        try:
            ser = BankSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            employee = get_acting_employee(request)
            if not employee:
                return Response({'error': 'Acting employee could not be resolved.'},
                                status=STATUS.HTTP_400_BAD_REQUEST)
            ser.save(created_by=employee)
            return Response(ser.data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update')
    def update_bank(self, request, pk=None):
        try:
            bank = Bank.objects.get(pk=pk)
            ser = BankSerializer(bank, data=request.data, partial=True)
            ser.is_valid(raise_exception=True)
            ser.save()
            return Response(ser.data)
        except Bank.DoesNotExist:
            return Response({'error': 'Bank not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)


class BankBranchViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @property
    def user_companies(self):
        return self.user_access_service_utils.get_user_company()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    @action(detail=False, methods=['GET'], url_path='utils')
    def utils(self,request):
        information = {}
        company_id = request.query_params.get('company_id')
        information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
        if company_id:
            information['banks'] = list(Bank.objects.filter(company__id=company_id).values('id','name'))

        return Response(information,status=STATUS.HTTP_200_OK)

    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        company = request.query_params.get('company_id')
        if not company:
            return Response({'error':"Company ID is required"})
        qs = BankBranch.objects.select_related('bank').filter(bank__company__id=company).order_by('bank', 'branch_name')
        if request.query_params.get('bank'):
            qs = qs.filter(bank_id=request.query_params['bank'])
        search = request.query_params.get('search',None)
        if search:
            qs = qs.filter(Q(branch_code__icontains=search)|
                           Q(branch_name__icontains=search)|
                           Q(bank_routing__icontains=search))
        return Response({'results': BankBranchSerializer(qs, many=True).data})

    @action(detail=False, methods=['POST'], url_path='create')
    def create_branch(self, request):
        try:
            ser = BankBranchSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            ser.save()
            return Response(ser.data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)


class BankAccountViewSet(viewsets.ViewSet):
    pagination_class = CustomPageNumberPagination
    permission_classes = [IsAuthenticated]

    @property
    def user_companies(self):
        return self.user_access_service_utils.get_user_company()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @property
    def _service(self):
        return BankAccountService()
    
    @action(detail=False, methods=['GET'], url_path='utils')
    def utils(self,request):
        information = {}
        company_id = request.query_params.get('company_id')
        information['status'] = dict(BankAccountStatus.choices)
        information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
        if company_id:
            information['banks'] = list(Bank.objects.filter(company__id=company_id).values('id','name'))

        return Response(information,status=STATUS.HTTP_200_OK)

    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        company = request.query_params.get('company_id')
        if not company:
            return Response({'error':'Company ID is required'},status=STATUS.HTTP_400_BAD_REQUEST)
        qs = BankAccount.objects.select_related('bank', 'currency').filter(bank__company__id=company).order_by('-created_at')
        if request.query_params.get('bank'):
            qs = qs.filter(bank_id=request.query_params['bank'])
        if request.query_params.get('status'):
            qs = qs.filter(status=request.query_params['status'])
        search = request.query_params.get('search')
        if search:
            qs = qs.filter(Q(branch_name__icontains=search)|
                           Q(account_number__icontains=search)|
                           Q(account_name__icontains=search))
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(BankAccountListSerializer(page, many=True).data)

    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            acc = BankAccount.objects.select_related(
                'bank', 'currency', 'tagged_ledger_account').get(pk=pk)
            return Response(BankAccountDetailSerializer(acc).data)
        except BankAccount.DoesNotExist:
            return Response({'error': 'Bank account not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['POST'], url_path='create')
    def create_account(self, request):
        try:
            ser = BankAccountCreateSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            employee = get_acting_employee(request)
            if not employee:
                return Response({'error': 'Acting employee could not be resolved.'},
                                status=STATUS.HTTP_400_BAD_REQUEST)
            acc = ser.save(created_by=employee)
            return Response(BankAccountDetailSerializer(acc).data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update')
    def update_account(self, request, pk=None):
        try:
            acc = BankAccount.objects.get(pk=pk)
            ser = BankAccountDetailSerializer(acc, data=request.data, partial=True)
            ser.is_valid(raise_exception=True)
            ser.save()
            return Response(ser.data)
        except BankAccount.DoesNotExist:
            return Response({'error': 'Bank account not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['POST'], url_path='change-status')
    def change_status(self, request, pk=None):
        try:
            acc = BankAccount.objects.get(pk=pk)
            to_status = request.data.get('status')
            if not to_status:
                return Response({'error': 'status is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)
            self._service.change_status(
                acc, to_status, note=request.data.get('note', ''),
                employee=get_acting_employee(request))
            return Response(BankAccountDetailSerializer(acc).data)
        except BankAccount.DoesNotExist:
            return Response({'error': 'Bank account not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['GET'], url_path='gl-balance')
    def gl_balance(self, request, pk=None):
        try:
            acc = BankAccount.objects.select_related('tagged_ledger_account').get(pk=pk)
            as_of = request.query_params.get('as_of')
            summary = self._service.get_gl_balance_summary(acc, as_of=as_of)
            tla = acc.tagged_ledger_account
            return Response({
                'bank_account': str(acc.pk),
                'as_of': as_of,
                'company': str(acc.company_id) if acc.company_id else None,
                'tagged_ledger_account': str(acc.tagged_ledger_account_id) if acc.tagged_ledger_account_id else None,
                'tagged_account_code': tla.code if tla else None,
                'tagged_account_name': tla.name if tla else None,
                'opening_balance': str(summary['opening_balance']),
                'period_debit': str(summary['period_debit']),
                'period_credit': str(summary['period_credit']),
                'closing_balance': str(summary['closing_balance']),
                # Back-compat: callers that read a single figure.
                'gl_balance': str(summary['closing_balance']),
            })
        except BankAccount.DoesNotExist:
            return Response({'error': 'Bank account not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['GET'], url_path='status-history')
    def status_history(self, request, pk=None):
        qs = BankAccount.objects.get(pk=pk).status_history.all()
        return Response({'results': BankAccountStatusHistorySerializer(qs, many=True).data})


class TreasuryConfigViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['GET'], url_path='get')
    def get_config(self, request):
        company_id = request.query_params.get('company')
        cfg = TreasuryAccountingConfig.objects.filter(company_id=company_id).first()
        if not cfg:
            return Response({'error': 'No treasury config for this company.'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        return Response(TreasuryAccountingConfigSerializer(cfg).data)

    @action(detail=False, methods=['POST'], url_path='create')
    def create_config(self, request):
        try:
            ser = TreasuryAccountingConfigSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            ser.save()
            return Response(ser.data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update')
    def update_config(self, request, pk=None):
        try:
            cfg = TreasuryAccountingConfig.objects.get(pk=pk)
            ser = TreasuryAccountingConfigSerializer(cfg, data=request.data, partial=True)
            ser.is_valid(raise_exception=True)
            ser.save()
            return Response(ser.data)
        except TreasuryAccountingConfig.DoesNotExist:
            return Response({'error': 'Config not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
