from django.core.exceptions import ValidationError as DjangoValidationError
import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied
from django.db import DatabaseError
from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error
from audit.utils import get_model_class_history
from audit.mixins import AuditLogMixin
from django.db.models import Count, Q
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
from system_manager.utils.metadata_builder import MetadataBuilder
from accounting.bank_management.utils.bank_account_service import BankAccountService
from accounting.bank_management.utils.request_context import get_acting_employee
from accounting.bank_management.utils.history_service import BankHistoryService
from snapshot.serializers import CompanyModelSnapshotListSerializer
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.company_scope import company_accessible, scoped_get, scoped_queryset
logger = logging.getLogger(__name__)

# Every list and lookup in this module reads alphabetically: a user scanning for
# a bank, a branch or an account looks for its name, not for whichever row was
# created last. Inactive rows sort to the bottom of their list rather than being
# hidden — the status filter is what removes them.
BANK_ORDERING = ('-is_active', 'name', 'short_name', '-created_at')
BRANCH_ORDERING = ('-is_active', 'bank__name', 'branch_name', 'branch_code', '-created_at')
ACCOUNT_ORDERING = ('-is_active', 'bank__name', 'account_name', 'account_number', '-created_at')


def bank_utils(request, user_companies, statuses=None, status_key='status', account_lists=False):
    """
    The utils payload shared by the bank, branch and account screens, on the
    MetadataBuilder contract: ``?static=true`` -> status choices and companies,
    ``?banks=true`` -> the company's banks, paged. ``account_lists`` adds what the
    account form picks from: ``?gl_accounts=true`` (ASSET posting accounts, the only
    ones a bank account may be tagged with; ``include_headers=true`` keeps the headers
    too, to pick a parent for a new account), ``?currencies=true`` and
    ``?branches=true`` (narrowed by an optional ``bank_id``).
    """
    builder = MetadataBuilder(request)
    if builder.wants('static'):
        if statuses is not None:
            builder.add_choices(status_key, statuses)
        builder.add_companies(user_companies)
    if builder.wants('banks'):
        builder.add_list('banks',
                         Bank.objects.filter(company__id=builder.require_accessible_company()).order_by('name', 'short_name'),
                         ['id', 'name'], ['name', 'short_name'])
    if account_lists:
        if builder.wants('gl_accounts'):
            builder.require_accessible_company()
            builder.add_posting_accounts('gl_accounts', postable_only=True, account_type='ASSET',
                                         include_headers=builder.wants('include_headers'))
        if builder.wants('currencies'):
            builder.require_accessible_company()
            builder.add_currencies()
        if builder.wants('branches'):
            branches = BankBranch.objects.filter(bank__company__id=builder.require_accessible_company(), is_active=True)
            if builder.param('bank_id'):
                branches = branches.filter(bank__id=builder.param('bank_id'))
            builder.add_list('branches', branches.order_by('branch_name', 'id'),
                             ['id', 'bank_id', 'branch_name', 'branch_code', 'bank_routing'],
                             ['branch_name', 'branch_code', 'bank_routing'])
    return builder.build()


def utils_response(build):
    """Run a utils builder; a bad or missing param is a 400, a company out of reach a 403."""
    try:
        return Response(build(), status=STATUS.HTTP_200_OK)
    except DjangoValidationError as e:
        return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)},
                        status=STATUS.HTTP_400_BAD_REQUEST)
    except PermissionDenied as e:
        # Caught here: the permission decorator turns anything that escapes into a 500.
        return Response({'error': flatten_error(e)}, status=STATUS.HTTP_403_FORBIDDEN)


def normalised_status(params, choices):
    """
    A status query param, upper-cased and validated against its enum.

    An unknown value is treated as "no filter" rather than silently matching
    nothing — a stale bookmark or a hand-edited URL should not return an empty
    list that looks like missing data.
    """
    value = (params.get('status') or '').strip().upper()
    return value if value in set(choices.values) else None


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
    
    @require_hrm_permission('bank-management', 'view')
    @action(detail=False, methods=['GET'], url_path='utils')
    def utils(self,request):
        return utils_response(lambda: bank_utils(request, self.user_companies, statuses=BankStatus.choices))

    @require_hrm_permission('bank-management', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        company = request.query_params.get('company_id')
        if not company:
            return Response({'error':"Company ID is required"},status=STATUS.HTTP_400_BAD_REQUEST)
        if not company_accessible(request, company):
            return Response({'error': 'You do not have access to this company.'},
                            status=STATUS.HTTP_403_FORBIDDEN)
        # `branch_count` drives the hub's nudge to register branches — see
        # BankSerializer. Branches stay optional; the count only makes their
        # absence visible.
        qs = (Bank.objects.select_related('company')
              .annotate(branch_count=Count('branches'))
              .filter(company__id=company)
              .order_by(*BANK_ORDERING))
        status_filter = normalised_status(request.query_params, BankStatus)
        if status_filter:
            qs = qs.filter(status=status_filter)
        search = request.query_params.get('search',None)
        if search:
            qs = qs.filter(Q(name__icontains=search)|
                           Q(short_name__icontains=search)|
                           Q(country__icontains=search)|
                           Q(status__icontains=search))
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(BankSerializer(page, many=True).data)

    @require_hrm_permission('bank-management', 'view')
    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            return Response(BankSerializer(scoped_get(request, Bank, pk=pk)).data)
        except Bank.DoesNotExist:
            return Response({'error': 'Bank not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('bank-management', 'create')
    @action(detail=False, methods=['POST'], url_path='create')
    def create_bank(self, request):
        if not company_accessible(request, request.data.get('company')):
            return Response({'error': 'You do not have access to this company.'},
                            status=STATUS.HTTP_403_FORBIDDEN)
        try:
            ser = BankSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            employee = get_acting_employee(request)
            if not employee:
                return Response({'error': 'Acting employee could not be resolved.'},
                                status=STATUS.HTTP_400_BAD_REQUEST)
            bank = ser.save(created_by=employee)
            AuditLogMixin().log_action(
                request=request,
                action='CREATE',
                instance=bank,
                changes={'name': bank.name, 'short_name': bank.short_name},
            )
            return Response(ser.data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-management', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update')
    def update_bank(self, request, pk=None):
        try:
            bank = scoped_get(request, Bank, pk=pk)
            if 'company' in request.data and not company_accessible(request, request.data.get('company')):
                return Response({'error': 'You do not have access to this company.'},
                                status=STATUS.HTTP_403_FORBIDDEN)
            old_data = BankSerializer(bank).data
            ser = BankSerializer(bank, data=request.data, partial=True)
            ser.is_valid(raise_exception=True)
            update_bank = ser.save()
            new_data = BankSerializer(update_bank).data
            audit_logger = AuditLogMixin()
            changes = audit_logger._get_changes(new_data=new_data,old_data=old_data)
            audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=update_bank,
                changes=changes
            )
            return Response(ser.data)
        except Bank.DoesNotExist:
            return Response({'error': 'Bank not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── history ──────────────────────────────────────────────────────────────
    @require_hrm_permission('bank-management', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-bank-history')
    def get_history(self, request, pk=None):
        """Return CRUDLog audit history for a Bank."""
        try:
            history = BankHistoryService().get_bank_history(pk, self.user_companies)
            return Response(history, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get_history (Bank): {message}", exc_info=True)
            return Response(
                {'error': f'An unexpected error occurred while fetching Bank history. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('bank-management', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-bank-model-history')
    def get_model_history(self, request):
        try:
            model_history = get_model_class_history(model_class=Bank,request=request)
            return Response(model_history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get Bank model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Bank model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get Bank model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )


class BankBranchViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @property
    def user_companies(self):
        return self.user_access_service_utils.get_user_company()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    @require_hrm_permission('bank-management', 'view')
    @action(detail=False, methods=['GET'], url_path='utils')
    def utils(self,request):
        return utils_response(lambda: bank_utils(request, self.user_companies))

    @require_hrm_permission('bank-management', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        # Either scope works: a bank already implies its company, and the
        # branch pickers (bank account form, the branches dialog) only know
        # which bank they are on. Requiring `company_id` regardless made those
        # callers get an error body back with a 200, which reads as "no
        # branches" rather than as a failure.
        company = request.query_params.get('company_id')
        bank = request.query_params.get('bank')
        if not company and not bank:
            return Response({'error': 'Company ID or bank is required.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        # Scoped either way: a bank on its own must also be one of the caller's.
        qs = scoped_queryset(request, BankBranch,
                             BankBranch.objects.select_related('bank').order_by(*BRANCH_ORDERING))
        if company:
            if not company_accessible(request, company):
                return Response({'error': 'You do not have access to this company.'},
                                status=STATUS.HTTP_403_FORBIDDEN)
            qs = qs.filter(bank__company__id=company)
        if bank:
            qs = qs.filter(bank_id=bank)
        search = request.query_params.get('search',None)
        if search:
            qs = qs.filter(Q(branch_code__icontains=search)|
                           Q(branch_name__icontains=search)|
                           Q(bank_routing__icontains=search))
        return Response({'results': BankBranchSerializer(qs, many=True).data})

    @require_hrm_permission('bank-management', 'create')
    @action(detail=False, methods=['POST'], url_path='create')
    def create_branch(self, request):
        try:
            ser = BankBranchSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            branch = ser.save()
            AuditLogMixin().log_action(
                request=request,
                action='CREATE',
                instance=branch,
                changes={'branch_code': branch.branch_code, 'branch_name': branch.branch_name},
            )
            return Response(ser.data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── history ──────────────────────────────────────────────────────────────
    @require_hrm_permission('bank-management', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-bank-branch-history')
    def get_history(self, request, pk=None):
        """Return CRUDLog audit history for a Bank Branch."""
        try:
            history = BankHistoryService().get_bank_branch_history(pk, self.user_companies)
            return Response(history, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get_history (BankBranch): {message}", exc_info=True)
            return Response(
                {'error': f'An unexpected error occurred while fetching Bank Branch history. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('bank-management', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-bank-branch-model-history')
    def get_model_history(self, request):
        try:
            model_history = get_model_class_history(model_class=BankBranch,request=request)
            return Response(model_history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get Bank Branch model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Bank Branch model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get Bank Branch model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )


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
    
    @require_hrm_permission('bank-accounts', 'view')
    @action(detail=False, methods=['GET'], url_path='utils')
    def utils(self,request):
        return utils_response(lambda: bank_utils(request, self.user_companies, statuses=BankAccountStatus.choices,
                                                 account_lists=True))

    @require_hrm_permission('bank-accounts', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        company = request.query_params.get('company_id')
        if not company:
            return Response({'error':'Company ID is required'},status=STATUS.HTTP_400_BAD_REQUEST)
        if not company_accessible(request, company):
            return Response({'error': 'You do not have access to this company.'},
                            status=STATUS.HTTP_403_FORBIDDEN)
        qs = (BankAccount.objects.select_related('bank', 'currency')
              .filter(bank__company__id=company)
              .order_by(*ACCOUNT_ORDERING))
        if request.query_params.get('bank'):
            qs = qs.filter(bank_id=request.query_params['bank'])
        status_filter = normalised_status(request.query_params, BankAccountStatus)
        if status_filter:
            qs = qs.filter(status=status_filter)
        search = request.query_params.get('search')
        if search:
            qs = qs.filter(Q(branch_name__icontains=search)|
                           Q(account_number__icontains=search)|
                           Q(account_name__icontains=search))
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(BankAccountListSerializer(page, many=True).data)

    @require_hrm_permission('bank-accounts', 'view')
    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            acc = scoped_queryset(request, BankAccount, BankAccount.objects.select_related(
                'bank', 'currency', 'tagged_ledger_account')).get(pk=pk)
            return Response(BankAccountDetailSerializer(acc).data)
        except BankAccount.DoesNotExist:
            return Response({'error': 'Bank account not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('bank-accounts', 'create')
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
            AuditLogMixin().log_action(
                request=request,
                action='CREATE',
                instance=acc,
                changes={'account_number': acc.account_number, 'account_name': acc.account_name},
            )
            return Response(BankAccountDetailSerializer(acc).data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-accounts', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update')
    def update_account(self, request, pk=None):
        try:
            acc = scoped_get(request, BankAccount, pk=pk)
            old_data = BankAccountDetailSerializer(acc).data
            ser = BankAccountDetailSerializer(acc, data=request.data, partial=True)
            ser.is_valid(raise_exception=True)
            updated_acc =ser.save()
            new_data = BankAccountDetailSerializer(updated_acc).data
            audit_logger = AuditLogMixin()
            changes = audit_logger._get_changes(new_data=new_data,old_data=old_data)
            audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=updated_acc,
                changes=changes
            )
            return Response(ser.data)
        except BankAccount.DoesNotExist:
            return Response({'error': 'Bank account not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-accounts', 'update')
    @action(detail=True, methods=['POST'], url_path='change-status')
    def change_status(self, request, pk=None):
        try:
            acc = scoped_get(request, BankAccount, pk=pk)
            to_status = request.data.get('status')
            if not to_status:
                return Response({'error': 'status is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)
            from_status = acc.status
            self._service.change_status(
                acc, to_status, note=request.data.get('note', ''),
                employee=get_acting_employee(request))
            AuditLogMixin().log_action(
                request=request,
                action='UPDATE',
                instance=acc,
                changes={'status': {'old': from_status, 'new': to_status}},
            )
            return Response(BankAccountDetailSerializer(acc).data)
        except BankAccount.DoesNotExist:
            return Response({'error': 'Bank account not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-accounts', 'view')
    @action(detail=True, methods=['GET'], url_path='gl-balance')
    def gl_balance(self, request, pk=None):
        try:
            acc = scoped_queryset(request, BankAccount, BankAccount.objects.select_related('tagged_ledger_account')).get(pk=pk)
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

    @require_hrm_permission('bank-accounts', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='status-history')
    def status_history(self, request, pk=None):
        qs = scoped_get(request, BankAccount, pk=pk).status_history.all()
        return Response({'results': BankAccountStatusHistorySerializer(qs, many=True).data})

    # ── history ──────────────────────────────────────────────────────────────
    @require_hrm_permission('bank-accounts', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-bank-account-history')
    def get_history(self, request, pk=None):
        """Return CRUDLog audit history for a Bank Account."""
        try:
            history = BankHistoryService().get_bank_account_history(pk, self.user_companies)
            return Response(history, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get_history (BankAccount): {message}", exc_info=True)
            return Response(
                {'error': f'An unexpected error occurred while fetching Bank Account history. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('bank-accounts', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-bank-account-model-history')
    def get_model_history(self, request):
        try:
            model_history = get_model_class_history(model_class=BankAccount,request=request)
            return Response(model_history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get Bank Account model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Bank Account model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get Bank Account model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )


class TreasuryConfigViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @property
    def user_companies(self):
        return self.user_access_service_utils.get_user_company()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    @require_hrm_permission('bank-management', 'view')
    @action(detail=False, methods=['GET'], url_path='get')
    def get_config(self, request):
        company_id = request.query_params.get('company')
        if not company_accessible(request, company_id):
            return Response({'error': 'No treasury config for this company.'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        cfg = TreasuryAccountingConfig.objects.filter(company_id=company_id).first()
        if not cfg:
            return Response({'error': 'No treasury config for this company.'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        return Response(TreasuryAccountingConfigSerializer(cfg).data)

    @require_hrm_permission('bank-management', 'create')
    @action(detail=False, methods=['POST'], url_path='create')
    def create_config(self, request):
        if not company_accessible(request, request.data.get('company')):
            return Response({'error': 'You do not have access to this company.'},
                            status=STATUS.HTTP_403_FORBIDDEN)
        try:
            ser = TreasuryAccountingConfigSerializer(data=request.data)
            ser.is_valid(raise_exception=True)
            cfg = ser.save()
            AuditLogMixin().log_action(
                request=request,
                action='CREATE',
                instance=cfg,
                changes={'company': str(cfg.company_id)},
            )
            return Response(ser.data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-management', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update')
    def update_config(self, request, pk=None):
        try:
            cfg = scoped_get(request, TreasuryAccountingConfig, pk=pk)
            # `company` is writable on this serializer; it must not move the
            # config into a company the caller cannot act in.
            if 'company' in request.data and not company_accessible(request, request.data.get('company')):
                return Response({'error': 'You do not have access to this company.'},
                                status=STATUS.HTTP_403_FORBIDDEN)
            old_data = {f: str(getattr(cfg, f, '')) for f in request.data.keys() if hasattr(cfg, f)}
            ser = TreasuryAccountingConfigSerializer(cfg, data=request.data, partial=True)
            ser.is_valid(raise_exception=True)
            ser.save()
            if old_data:
                AuditLogMixin().log_action(
                    request=request,
                    action='UPDATE',
                    instance=cfg,
                    changes={'before': old_data},
                )
            return Response(ser.data)
        except TreasuryAccountingConfig.DoesNotExist:
            return Response({'error': 'Config not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── history ──────────────────────────────────────────────────────────────
    @require_hrm_permission('bank-management', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-treasury-config-history')
    def get_history(self, request, pk=None):
        """Return CRUDLog audit history for a Treasury Accounting Config."""
        try:
            history = BankHistoryService().get_treasury_config_history(pk, self.user_companies)
            return Response(history, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get_history (TreasuryAccountingConfig): {message}", exc_info=True)
            return Response(
                {'error': f'An unexpected error occurred while fetching Treasury Accounting Config history. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('bank-management', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-treasury-config-model-history')
    def get_model_history(self, request):
        try:
            model_history = get_model_class_history(model_class=TreasuryAccountingConfig,request=request)
            return Response(model_history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get Treasury Accounting Config model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Treasury Accounting Config model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get Treasury Accounting Config model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
