import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from snapshot.models import CompanyModelSnapShot
from requisition_management.pagination import CustomPageNumberPagination
from accounting.bank_management.models import BankAccount
from accounting.bank_management.utils.request_context import get_acting_employee
from accounting.cash_management.models import RestrictedCashTag
from accounting.cash_management.utils.cash_position_service import CashPositionService
from accounting.cash_management.utils.history_service import CashHistoryService
from audit.mixins import AuditLogMixin
from audit.utils import get_model_class_history
from django.db import DatabaseError
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.metadata_builder import MetadataBuilder
from accounting.bank_management.views.bank_master_viewset import utils_response
from snapshot.serializers import CompanyModelSnapshotListSerializer
from django.db.models import Q,F
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.company_scope import scoped_get

logger = logging.getLogger(__name__)


class CashManagementViewSet(viewsets.ViewSet):
    pagination_class = CustomPageNumberPagination
    permission_classes = [IsAuthenticated]

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @property
    def _service(self):
        return CashPositionService()
    
    @property
    def user_companies(self):
        return self.user_access_service_utils.get_user_company()[1]
    
    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    @require_hrm_permission('cash-management', 'view')
    @action(detail=False, methods=['GET'], url_path='utils')
    def utils(self, request):
        def build():
            builder = MetadataBuilder(request)
            if builder.wants('static'):
                builder.add_companies(self.user_companies)
            if builder.wants('bank_accounts'):
                builder.require_accessible_company()
                builder.add_bank_accounts_with_bank()
            return builder.build()
        return utils_response(build)

    @require_hrm_permission('cash-management', 'view')
    @action(detail=False, methods=['GET'], url_path='bank-position')
    def bank_position(self, request):
        try:
            acc = scoped_get(request, BankAccount, pk=request.query_params['bank_account'])
            return Response(self._service.bank_position(acc, request.query_params.get('as_of')))
        except BankAccount.DoesNotExist:
            return Response({'error': 'Bank account not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('cash-management', 'view')
    @action(detail=False, methods=['GET'], url_path='company-position')
    def company_position(self, request):
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response({'error':'Company ID is required'},status=STATUS.HTTP_400_BAD_REQUEST)
            company = scoped_get(request, CompanyModelSnapShot, pk=company_id)
            data = self._service.company_position(company, request.query_params.get('as_of'))
            page = self.paginator.paginate_queryset(data.get('accounts', []), request)
            if page is not None:
                response = self.paginator.get_paginated_response(page)
                response.data['company'] = data['company']
                response.data['as_of'] = data['as_of']
                response.data['totals'] = data['totals']
                return response
            return Response(data)
        except CompanyModelSnapShot.DoesNotExist:
            return Response({'error': 'Company not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('cash-management', 'view')
    @action(detail=False, methods=['GET'], url_path='group-position')
    def group_position(self, request):
        """
        Positions of the caller's companies: all of them, or those named in
        ``companies`` (comma-separated) or ``company_id``. Naming one out of reach is a 403.
        """
        params = request.query_params
        ids = {x.strip() for x in f"{params.get('companies', '')},{params.get('company_id', '')}".split(',') if x.strip()}
        companies = list(self.user_companies)
        if ids:
            if not ids <= {str(company.pk) for company in companies}:
                return Response({'error': 'You do not have access to this company.'},
                                status=STATUS.HTTP_403_FORBIDDEN)
            companies = [company for company in companies if str(company.pk) in ids]
        return Response(self._service.group_position(companies, request.query_params.get('as_of')))

    @require_hrm_permission('cash-management', 'view')
    @action(detail=False, methods=['GET'], url_path='concentration')
    def concentration(self, request):
        try:
            company = scoped_get(request, CompanyModelSnapShot, pk=request.query_params['company'])
            return Response({'results': self._service.concentration(company, request.query_params.get('as_of'))})
        except CompanyModelSnapShot.DoesNotExist:
            return Response({'error': 'Company not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('cash-management', 'update')
    @action(detail=False, methods=['POST'], url_path='restrict')
    def restrict(self, request):
        try:
            acc = scoped_get(request, BankAccount, pk=request.data['bank_account'])
            tag = RestrictedCashTag.objects.create(
                bank_account=acc, reason=request.data.get('reason', ''),
                amount=request.data['amount'], release_date=request.data.get('release_date'),
                created_by=get_acting_employee(request))
            AuditLogMixin().log_action(
                request=request,
                action='CREATE',
                instance=tag,
                changes={
                    'bank_account': str(acc.pk),
                    'reason': tag.reason,
                    'amount': str(tag.amount),
                    'release_date': tag.release_date.isoformat() if tag.release_date else None,
                },
                operation='Created Restricted Cash Tag',
            )
            return Response({'id': str(tag.pk), 'message': 'Restricted cash tag created.'},
                            status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('cash-management', 'release')
    @action(detail=True, methods=['POST'], url_path='release-restriction')
    def release_restriction(self, request, pk=None):
        try:
            tag = scoped_get(request, RestrictedCashTag, pk=pk)
            tag.is_active = False
            tag.save(update_fields=['is_active'])
            AuditLogMixin().log_action(
                request=request,
                action='UPDATE',
                instance=tag,
                changes={'is_active': {'old': True, 'new': False}},
                operation='Released Restricted Cash Tag',
            )
            return Response({'message': 'Restriction released.'})
        except RestrictedCashTag.DoesNotExist:
            return Response({'error': 'Tag not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    # ── history ──────────────────────────────────────────────────────────────
    @require_hrm_permission('cash-management', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-cash-history')
    def get_history(self, request, pk=None):
        """Return CRUDLog audit history for a Restricted Cash Tag."""
        try:
            history = CashHistoryService().get_restricted_cash_tag_history(pk, self.user_companies)
            return Response(history, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get_history (RestrictedCashTag): {message}", exc_info=True)
            return Response(
                {'error': f'An unexpected error occurred while fetching Restricted Cash Tag history. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('cash-management', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-cash-model-history')
    def get_model_history(self, request):
        try:
            model_history = get_model_class_history(model_class=RestrictedCashTag,request=request)
            return Response(model_history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get Restricted Cash Tag model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Restricted Cash Tag model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get Restricted Cash Tag model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
