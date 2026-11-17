"""
CUSTOMER MANAGEMENT API — mounted at /api/customer-management/

customers/        (feature 'customers')
  GET  fetch/                ?company ?search ?customer_group ?customer_type ?is_active ?credit_hold ?salesperson ?with_balance
  GET  dropdown/             ?company ?search            active customers for document pickers
  GET  lookups/              ?company                    groups, terms, VAT codes, currencies, accounts, projects, staff
  GET  {id}/detail/
  POST create/
  PUT  {id}/update/
  DEL  {id}/delete/          refused once the customer is used — deactivate instead
  POST {id}/credit-hold/     {hold, reason}              ('customers', 'credit-hold')
  GET  {id}/credit/          exposure vs limit
  GET  {id}/overview/        Customer 360
  GET  {id}/get-history/  ·  get-model-history/
customer-groups/  (feature 'customer-groups')   fetch/ dropdown/ create/ {id}/update/ {id}/delete/ get-model-history/
payment-terms/    (feature 'payment-terms')     fetch/ dropdown/ create/ {id}/update/ {id}/delete/ {id}/schedule/ get-model-history/
"""
import logging
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import ProtectedError, Q
from rest_framework import status as STATUS, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.document_api import CompanyScopedViewSetMixin

from customer_management.models import Customer, CustomerGroup, PaymentTerm
from customer_management.serializers.customer_serializers import (
    CustomerDetailSerializer, CustomerGroupSerializer, CustomerListSerializer, CustomerWriteSerializer,
    PaymentTermSerializer, PaymentTermWriteSerializer,
)
from customer_management.utils.credit_service import customer_exposure
from customer_management.utils.customer_ledger import balances_by_customer
from customer_management.utils.customer_overview import customer_overview
from customer_management.utils.payment_terms import due_schedule

logger = logging.getLogger(__name__)
TRUE = ('true', '1', 'yes')


class _MasterViewSet(CompanyScopedViewSetMixin, viewsets.ViewSet):
    """Create / update / delete for a company-owned master record with a write serializer."""
    model = None
    read_serializer = None
    write_serializer = None
    label = ''

    def _company(self, request):
        return self.company_for(request.data.get('company') or request.query_params.get('company'))

    def _create(self, request, **extra):
        try:
            company = self._company(request)
            with transaction.atomic():
                serializer = self.write_serializer(data=request.data, context={'company': company})
                serializer.is_valid(raise_exception=True)
                obj = serializer.save(company=company, **extra)
            self.audit('CREATE', obj, operation=f'create {self.label}')
            return Response({'message': f'{self.label.title()} created.',
                             'data': self.read_serializer(obj, context={'request': request}).data},
                            status=STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    def _update(self, request, pk, **extra):
        try:
            obj = self.get_scoped(self.model, pk)
            before = self.read_serializer(obj, context={'request': request}).data
            with transaction.atomic():
                serializer = self.write_serializer(
                    instance=obj, data=request.data, partial=True, context={'company': obj.company})
                serializer.is_valid(raise_exception=True)
                obj = serializer.save(**extra)
            after = self.read_serializer(obj, context={'request': request}).data
            self.audit('UPDATE', obj, operation=f'update {self.label}', changes=self.diff(before, after))
            return Response({'message': f'{self.label.title()} updated.', 'data': after})
        except Exception as exc:
            return self.error(exc)

    def _delete(self, request, pk):
        try:
            obj = self.get_scoped(self.model, pk)
            self.audit('DELETE', obj, operation=f'delete {self.label}')
            obj.delete()
            return Response({'message': f'{self.label.title()} deleted.'})
        except ProtectedError:
            return Response({'error': f'This {self.label} is already in use. Deactivate it instead.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as exc:
            return self.error(exc)


class CustomerViewSet(_MasterViewSet):
    model = Customer
    read_serializer = CustomerDetailSerializer
    write_serializer = CustomerWriteSerializer
    label = 'customer'

    @require_hrm_permission('customers', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            p = request.query_params
            qs = self.scoped(Customer).select_related(
                'customer_group', 'salesperson', 'payment_term', 'customer_group__default_payment_term')
            if p.get('search'):
                term = p['search'].strip()
                qs = qs.filter(Q(customer_name__icontains=term) | Q(customer_code__icontains=term)
                               | Q(trade_name__icontains=term) | Q(contact_no__icontains=term)
                               | Q(bin_no__icontains=term))
            for field in ('customer_group', 'customer_type', 'salesperson'):
                if p.get(field):
                    qs = qs.filter(**{field: p[field]})
            if p.get('is_active') not in (None, ''):
                qs = qs.filter(is_active=p['is_active'].lower() in TRUE)
            if p.get('credit_hold') not in (None, ''):
                qs = qs.filter(credit_hold=p['credit_hold'].lower() in TRUE)
            page = self.paginator.paginate_queryset(qs.order_by('customer_name'), request)
            context = {'request': request}
            if p.get('with_balance', 'true').lower() in TRUE and page:
                context['balances'] = {}
                for company in {c.company for c in page}:
                    context['balances'].update(balances_by_customer(
                        company, customers=[c for c in page if c.company_id == company.pk]))
            return self.paginator.get_paginated_response(CustomerListSerializer(page, many=True, context=context).data)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('customers', 'view')
    @action(detail=False, methods=['GET'], url_path='dropdown', permission_classes=[IsAuthenticated])
    def dropdown(self, request):
        try:
            qs = self.scoped(Customer).filter(is_active=True)
            if request.query_params.get('search'):
                term = request.query_params['search']
                qs = qs.filter(Q(customer_name__icontains=term) | Q(customer_code__icontains=term))
            if request.query_params.get('customer_type'):
                qs = qs.filter(customer_type=request.query_params['customer_type'])
            rows = qs.select_related('payment_term', 'customer_group__default_payment_term').order_by('customer_name')[:200]
            return Response({'data': [{
                'id': str(c.pk), 'customer_code': c.customer_code, 'customer_name': c.customer_name,
                'customer_type': c.customer_type, 'credit_hold': c.credit_hold,
                'payment_term': str(c.effective_payment_term.pk) if c.effective_payment_term else None,
                'default_tax_code': str(c.default_tax_code_id) if c.default_tax_code_id else None,
                'currency': str(c.currency_id) if c.currency_id else None,
                'intercompany_company': str(c.intercompany_company_id) if c.intercompany_company_id else None,
            } for c in rows]})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('customers', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        try:
            from accounting.models import Account, Currency
            from accounting.tax_management.models import TaxCode, TaxType
            from project_management.models import Project
            from snapshot.models import EmployeeModelSnapshot
            company = self.company_for(request.query_params.get('company'))
            return Response({'data': {
                'customer_types': [{'value': v, 'label': l} for v, l in Customer._meta.get_field('customer_type').choices],
                'customer_groups': list(CustomerGroup.objects.filter(company=company, is_active=True)
                                        .values('id', 'code', 'name')),
                'payment_terms': list(PaymentTerm.objects.filter(company=company, is_active=True)
                                      .values('id', 'code', 'name', 'due_days')),
                'tax_codes': list(TaxCode.objects.filter(company=company, is_active=True, tax_type=TaxType.VAT_OUTPUT)
                                  .values('id', 'code', 'name', 'rate')),
                'currencies': list(Currency.objects.filter(company=company).values('id', 'code', 'name')),
                'accounts': list(Account.objects.filter(company=company, is_active=True, is_header=False,
                                                        account_type='ASSET').values('id', 'code', 'name')),
                # Project and employee snapshots are keyed by project_code / employee_id.
                'projects': list(Project.objects.filter(project_type__company=company)
                                 .values('project_code', 'project_name')),
                'salespeople': list(EmployeeModelSnapshot.objects.filter(company_reference_id=company.reference_id)
                                    .values('employee_id', 'employee_full_name')),
                'sister_companies': [{'id': str(c.pk), 'company_name': c.company_name}
                                     for c in self.user_companies if c.pk != company.pk],
            }})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('customers', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            customer = self.get_scoped(Customer, pk)
            return Response({'data': CustomerDetailSerializer(customer, context={'request': request}).data})
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('customers', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_customer(self, request):
        return self._create(request, created_by=self.employee, last_updated_by=self.employee)

    @require_hrm_permission('customers', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_customer(self, request, pk=None):
        return self._update(request, pk, last_updated_by=self.employee)

    @require_hrm_permission('customers', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_customer(self, request, pk=None):
        return self._delete(request, pk)

    @require_hrm_permission('customers', 'credit-hold')
    @action(detail=True, methods=['POST'], url_path='credit-hold', permission_classes=[IsAuthenticated])
    def credit_hold(self, request, pk=None):
        try:
            customer = self.get_scoped(Customer, pk)
            hold = str(request.data.get('hold', '')).lower() in TRUE
            reason = (request.data.get('reason') or '').strip()
            if hold and not reason:
                raise ValueError('Give a reason for putting the customer on hold.')
            before = {'credit_hold': customer.credit_hold, 'credit_hold_reason': customer.credit_hold_reason}
            customer.credit_hold, customer.credit_hold_reason = hold, reason if hold else ''
            customer.last_updated_by = self.employee
            customer.save(update_fields=['credit_hold', 'credit_hold_reason', 'last_updated_by', 'last_updated_at'])
            self.audit('UPDATE', customer, operation='credit hold' if hold else 'credit release',
                       changes=self.diff(before, {'credit_hold': customer.credit_hold,
                                                  'credit_hold_reason': customer.credit_hold_reason}))
            return Response({'message': 'Customer put on credit hold.' if hold else 'Credit hold released.',
                             'data': CustomerDetailSerializer(customer, context={'request': request}).data})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('customers', 'view')
    @action(detail=True, methods=['GET'], url_path='credit', permission_classes=[IsAuthenticated])
    def credit(self, request, pk=None):
        try:
            return Response({'data': customer_exposure(self.get_scoped(Customer, pk))})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('customers', 'view')
    @action(detail=True, methods=['GET'], url_path='overview', permission_classes=[IsAuthenticated])
    def overview(self, request, pk=None):
        try:
            return Response({'data': customer_overview(self.get_scoped(Customer, pk))})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('customers', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(Customer, pk), 'Customer')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('customers', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(Customer)


class CustomerGroupViewSet(_MasterViewSet):
    model = CustomerGroup
    read_serializer = CustomerGroupSerializer
    write_serializer = CustomerGroupSerializer
    label = 'customer group'

    @require_hrm_permission('customer-groups', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        qs = self.scoped(CustomerGroup).select_related('default_payment_term', 'ar_account')
        if request.query_params.get('search'):
            qs = qs.filter(Q(name__icontains=request.query_params['search'])
                           | Q(code__icontains=request.query_params['search']))
        return self.paginated(qs.order_by('name'), CustomerGroupSerializer)

    @require_hrm_permission('customer-groups', 'view')
    @action(detail=False, methods=['GET'], url_path='dropdown', permission_classes=[IsAuthenticated])
    def dropdown(self, request):
        return Response({'data': list(self.scoped(CustomerGroup).filter(is_active=True).values('id', 'code', 'name'))})

    @require_hrm_permission('customer-groups', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_group(self, request):
        return self._create(request)

    @require_hrm_permission('customer-groups', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_group(self, request, pk=None):
        return self._update(request, pk)

    @require_hrm_permission('customer-groups', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_group(self, request, pk=None):
        return self._delete(request, pk)

    @require_hrm_permission('customer-groups', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(CustomerGroup, pk), 'Customer Group')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('customer-groups', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(CustomerGroup)


class PaymentTermViewSet(_MasterViewSet):
    model = PaymentTerm
    read_serializer = PaymentTermSerializer
    write_serializer = PaymentTermWriteSerializer
    label = 'payment term'

    @require_hrm_permission('payment-terms', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        qs = self.scoped(PaymentTerm).prefetch_related('installments')
        if request.query_params.get('search'):
            qs = qs.filter(Q(name__icontains=request.query_params['search'])
                           | Q(code__icontains=request.query_params['search']))
        return self.paginated(qs, PaymentTermSerializer)

    @require_hrm_permission('payment-terms', 'view')
    @action(detail=False, methods=['GET'], url_path='dropdown', permission_classes=[IsAuthenticated])
    def dropdown(self, request):
        return Response({'data': list(self.scoped(PaymentTerm).filter(is_active=True)
                                      .values('id', 'code', 'name', 'due_days'))})

    @require_hrm_permission('payment-terms', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_term(self, request):
        return self._create(request, created_by=self.employee)

    @require_hrm_permission('payment-terms', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_term(self, request, pk=None):
        return self._update(request, pk)

    @require_hrm_permission('payment-terms', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_term(self, request, pk=None):
        return self._delete(request, pk)

    @require_hrm_permission('payment-terms', 'view')
    @action(detail=True, methods=['GET'], url_path='schedule', permission_classes=[IsAuthenticated])
    def schedule(self, request, pk=None):
        try:
            term = self.get_scoped(PaymentTerm, pk)
            on = date.fromisoformat(request.query_params.get('date') or date.today().isoformat())
            amount = Decimal(request.query_params.get('amount') or '100')
            return Response({'data': [{'due_date': d, 'amount': a} for d, a in due_schedule(term, on, amount)]})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('payment-terms', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(PaymentTerm, pk), 'Payment Term')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('payment-terms', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(PaymentTerm)
