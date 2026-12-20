import logging

from django.http import HttpResponse

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination
from system_manager.error_flattener import flatten_error

from accounting.bank_reconciliation.models import BankStatement, Reconciliation,BankAccount,StatementStatus
from accounting.bank_reconciliation.serializers.reconciliation_serializers import (
    BankStatementListSerializer, BankStatementDetailSerializer, ReconciliationSerializer,
)
from accounting.bank_reconciliation.utils.reconciliation_service import ReconciliationService
from accounting.bank_reconciliation.utils.statement_export import export_statement
from accounting.bank_management.utils.request_context import get_acting_employee
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.metadata_builder import MetadataBuilder
from accounting.bank_management.views.bank_master_viewset import utils_response
from snapshot.serializers import CompanyModelSnapshotListSerializer
from django.db.models import Q
from django.db.models import F
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.company_scope import company_accessible, scoped_get, scoped_queryset

logger = logging.getLogger(__name__)


class ReconciliationViewSet(viewsets.ViewSet):
    pagination_class = CustomPageNumberPagination
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @property
    def _service(self):
        return ReconciliationService()
    
    @property
    def user_companies(self):
        return self.user_access_service_utils.get_user_company()[1]
    
    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    @require_hrm_permission('bank-reconciliation', 'view')
    @action(detail=False, methods=['GET'], url_path='utils')
    def utility_information(self,request):
        def build():
            builder = MetadataBuilder(request)
            if builder.wants('static'):
                builder.add_choices('bank_statement_status', StatementStatus.choices)
                builder.add_companies(self.user_companies)
            if builder.wants('bank_accounts'):
                builder.require_accessible_company()
                builder.add_bank_accounts_with_bank()
            return builder.build()
        return utils_response(build)

    # ── statements ──────────────────────────────────────────────────────────
    @require_hrm_permission('bank-reconciliation', 'import')
    @action(detail=False, methods=['POST'], url_path='import-statement')
    def import_statement(self, request):
        try:
            file_obj = request.FILES.get('file')
            if not file_obj:
                return Response({'error': 'file is required (multipart upload).'},
                                status=STATUS.HTTP_400_BAD_REQUEST)
            statement = self._service.import_statement(
                request.data, file_obj, get_acting_employee(request))
            return Response(BankStatementDetailSerializer(statement).data, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-reconciliation', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch-statements')
    def fetch_statements(self, request):
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response({'error':'Company ID is required'},status=STATUS.HTTP_400_BAD_REQUEST)
        if not company_accessible(request, company_id):
            return Response({'error': 'You do not have access to this company.'},
                            status=STATUS.HTTP_403_FORBIDDEN)
        qs = BankStatement.objects.filter(company__id=company_id).select_related('bank_account').order_by('-statement_date')
        if request.query_params.get('bank_account'):
            qs = qs.filter(bank_account_id=request.query_params['bank_account'])
        if request.query_params.get('status'):
            qs = qs.filter(status=request.query_params['status'])
        search = request.query_params.get('search')
        if search:
            qs = qs.filter(Q(bank_account__account_number__icontains=search)|
                           Q(bank_account__account_name__icontains=search)|
                           Q(import_ref__icontains=search))
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(BankStatementListSerializer(page, many=True).data)

    @require_hrm_permission('bank-reconciliation', 'view')
    @action(detail=True, methods=['GET'], url_path='get-statement')
    def get_statement(self, request, pk=None):
        try:
            stmt = scoped_queryset(request, BankStatement, BankStatement.objects.prefetch_related('lines')).get(pk=pk)
            return Response(BankStatementDetailSerializer(stmt).data)
        except BankStatement.DoesNotExist:
            return Response({'error': 'Statement not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('bank-reconciliation', 'export')
    @action(detail=True, methods=['GET'], url_path='export-statement')
    def export_statement(self, request, pk=None):
        try:
            stmt = scoped_queryset(request, BankStatement, BankStatement.objects.select_related('bank_account', 'bank_account__bank')).get(pk=pk)
            content, content_type, ext = export_statement(stmt, request.query_params.get('format', 'pdf'))
            resp = HttpResponse(content, content_type=content_type)
            resp['Content-Disposition'] = f'attachment; filename="reconciliation_{pk}.{ext}"'
            return resp
        except BankStatement.DoesNotExist:
            return Response({'error': 'Statement not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── matching ──────────────────────────────────────────────────────────────
    @require_hrm_permission('bank-reconciliation', 'update')
    @action(detail=True, methods=['POST'], url_path='auto-match')
    def auto_match(self, request, pk=None):
        try:
            stmt = scoped_get(request, BankStatement, pk=pk)
            result = self._service.auto_match(stmt)
            return Response(result)
        except BankStatement.DoesNotExist:
            return Response({'error': 'Statement not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-reconciliation', 'view')
    @action(detail=False, methods=['GET'], url_path='suggest-matches')
    def suggest_matches(self, request):
        try:
            line_id = request.query_params.get('statement_line')
            if not line_id:
                return Response({'error': 'statement_line is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)
            return Response({'suggestions': self._service.suggest(line_id)})
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-reconciliation', 'update')
    @action(detail=False, methods=['POST'], url_path='manual-match')
    def manual_match(self, request):
        try:
            sline = self._service.manual_match(
                request.data['statement_line'], request.data['journal_line'],
                get_acting_employee(request))
            return Response({'message': 'Matched.', 'statement_line': str(sline.pk)})
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-reconciliation', 'update')
    @action(detail=False, methods=['POST'], url_path='unmatch')
    def unmatch(self, request):
        try:
            self._service.unmatch(request.data['statement_line'])
            return Response({'message': 'Unmatched.'})
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-reconciliation', 'view')
    @action(detail=False, methods=['GET'], url_path='suggest-split')
    def suggest_split(self, request):
        try:
            line_id = request.query_params.get('statement_line')
            if not line_id:
                return Response({'error': 'statement_line is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)
            combos = self._service.suggest_split(line_id, request.query_params.get('max_terms', 4))
            return Response({'combinations': combos})
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-reconciliation', 'update')
    @action(detail=False, methods=['POST'], url_path='split-match')
    def split_match(self, request):
        try:
            result = self._service.split_match(
                request.data['statement_line'], request.data.get('journal_lines') or [],
                get_acting_employee(request))
            return Response(result)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-reconciliation', 'view')
    @action(detail=False, methods=['GET'], url_path='suggest-group')
    def suggest_group(self, request):
        try:
            line_id = request.query_params.get('statement_line')
            if not line_id:
                return Response({'error': 'statement_line is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)
            combos = self._service.suggest_group(line_id, request.query_params.get('max_terms', 4))
            return Response({'combinations': combos})
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-reconciliation', 'update')
    @action(detail=False, methods=['POST'], url_path='group-match')
    def group_match(self, request):
        try:
            result = self._service.group_match(
                request.data.get('statement_lines') or [], request.data['journal_line'],
                get_acting_employee(request))
            return Response(result)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-reconciliation', 'create')
    @action(detail=False, methods=['POST'], url_path='create-adjustment')
    def create_adjustment(self, request):
        try:
            txn = self._service.create_adjustment(
                request.data['statement_line'], request.data, get_acting_employee(request))
            return Response({'message': 'Adjustment posted.', 'bank_transaction': str(txn.pk)},
                            status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── manual / file-less reconciliation (cash-book voucher entry) ────────────
    @require_hrm_permission('bank-reconciliation', 'view')
    @action(detail=False, methods=['GET'], url_path='load-vouchers')
    def load_vouchers(self, request):
        try:
            bank_account = request.query_params.get('bank_account')
            if not bank_account:
                return Response({'error': 'bank_account is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)
            data = self._service.load_vouchers(
                bank_account,
                from_date=request.query_params.get('from_date'),
                to_date=request.query_params.get('to_date'),
                pending_only=request.query_params.get('pending_only') in ('1', 'true', 'True'),
            )
            rows = data.pop('rows')
            page = self.paginator.paginate_queryset(rows, request)
            response = self.paginator.get_paginated_response(page)
            response.data.update(data)
            return response
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-reconciliation', 'create')
    @action(detail=False, methods=['POST'], url_path='reconcile-vouchers')
    def reconcile_vouchers(self, request):
        try:
            result = self._service.reconcile_vouchers(
                request.data.get('bank_account'), request.data.get('items') or [],
                get_acting_employee(request))
            return Response(result, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-reconciliation', 'create')
    @action(detail=False, methods=['POST'], url_path='unreconcile-vouchers')
    def unreconcile_vouchers(self, request):
        try:
            result = self._service.unreconcile_vouchers(
                request.data.get('bank_account'), request.data.get('journal_lines') or [])
            return Response(result)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── reconciliations ────────────────────────────────────────────────────────
    @require_hrm_permission('bank-reconciliation', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response({'error':'Company ID is required'},status=STATUS.HTTP_400_BAD_REQUEST)
        if not company_accessible(request, company_id):
            return Response({'error': 'You do not have access to this company.'},
                            status=STATUS.HTTP_403_FORBIDDEN)
        qs = Reconciliation.objects.select_related('bank_account', 'statement').filter(company__id=company_id).order_by('-created_at')
        if request.query_params.get('bank_account'):
            qs = qs.filter(bank_account_id=request.query_params['bank_account'])
        if request.query_params.get('status'):
            qs = qs.filter(status=request.query_params['status'])
        # search = request.query_params.get('search')
        # if search:
        #     qs = qs.filter(Q())
        page = self.paginator.paginate_queryset(qs, request)
        return self.paginator.get_paginated_response(ReconciliationSerializer(page, many=True).data)

    @require_hrm_permission('bank-reconciliation', 'update')
    @action(detail=True, methods=['POST'], url_path='close')
    def close(self, request, pk=None):
        try:
            recon = self._service.close(pk, get_acting_employee(request))
            return Response(ReconciliationSerializer(recon).data)
        except Reconciliation.DoesNotExist:
            return Response({'error': 'Reconciliation not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('bank-reconciliation', 'create')
    @action(detail=True, methods=['POST'], url_path='reopen')
    def reopen(self, request, pk=None):
        try:
            recon = self._service.reopen(pk, get_acting_employee(request))
            return Response(ReconciliationSerializer(recon).data)
        except Reconciliation.DoesNotExist:
            return Response({'error': 'Reconciliation not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
