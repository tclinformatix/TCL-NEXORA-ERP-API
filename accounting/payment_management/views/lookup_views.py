"""
Payment reference-data lookups (picker sources for the frontend create form).

Thin, read-only, company-scoped endpoints that feed the Payment (AP) create modal —
companies, bank accounts, vendors, chart-of-accounts, cost centers, cheques — so the UI
picks real records without borrowing OTHER features' permission-gated list endpoints
(a payment-only user would 403 on those). Every action is gated by the module's own
``payment-management`` permission and scoped to the caller's companies.

Mirrors ``construction_contract/lookup_views.py``.

Base path ``/api/accounting/payment/lookups/``:
  - ``companies``                              → the caller's accessible companies
  - ``bank-accounts?company_id=&search=``      → active bank accounts
  - ``suppliers?company_id=&search=``          → active vendors
  - ``accounts?company_id=&search=``           → postable chart-of-accounts (debit / AIT)
  - ``cost-centers?company_id=&search=``       → active cost centers
  - ``cheques?company_id=&bank_account=&search=`` → issuable (DRAFT, direction=ISSUED) cheques
  - ``purchase-orders?company_id=&supplier=``    → the supplier's live POs + unbilled headroom
"""

import logging
from decimal import Decimal

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from django.core.exceptions import ValidationError
from django.db.models import Q

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

logger = logging.getLogger(__name__)

_LIMIT = 100  # picker lists are type-ahead; cap the payload


class PaymentLookupUtils:
    """Company-scoped option lists for the payment create form."""

    def __init__(self, request):
        self.request = request

    def _search(self):
        return (self.request.query_params.get('search') or '').strip()

    @property
    def _user_companies(self):
        _, user_companies = UserAccessServiceUtils(self.request).get_user_company()
        return user_companies

    def _require_company(self):
        """Resolve + validate the requested company against the caller's scope."""
        company_id = self.request.query_params.get('company_id') or self.request.query_params.get('company')
        if not company_id:
            raise ValidationError('company_id is required.')
        if not any(str(c.pk) == str(company_id) for c in self._user_companies):
            raise ValidationError('Company not found, or not accessible for your account.')
        return company_id

    # ---- companies (top of the scope chain) ----
    def companies(self):
        search = self._search()
        out = []
        for c in self._user_companies:
            if search and search.lower() not in (c.company_name or '').lower():
                continue
            out.append({'id': str(c.pk), 'label': c.company_name})
        return sorted(out, key=lambda o: o['label'] or '')[:_LIMIT]

    # ── sources: one per picker, shared by lookups/<resource>/ and payment/utils/ ──────────
    # Each returns (ordered queryset, row builder, searched fields) for one company.

    def _bank_accounts(self, company_id):
        """The debit cash leg; the payment's company is derived from it."""
        from accounting.bank_management.models import BankAccount, BankAccountStatus

        def row(b):
            bank_name = getattr(getattr(b, 'bank', None), 'name', '') or ''
            label = f"{bank_name} — {b.account_number}".strip(' —')
            if b.account_name:
                label = f"{label} ({b.account_name})"
            return {
                'id': str(b.id), 'label': label, 'account_number': b.account_number,
                'currency': getattr(b.currency, 'code', None),
                'currency_id': str(b.currency_id) if b.currency_id else None,
            }

        qs = BankAccount.objects.select_related('bank', 'currency').filter(
            company__id=company_id, status=BankAccountStatus.ACTIVE)
        return (qs.order_by('account_name', 'account_number', 'pk'), row,
                ['account_number', 'account_name', 'bank__name'])

    def _suppliers(self, company_id):
        from supplier_management.models import Vendor
        qs = Vendor.objects.filter(company__id=company_id, is_active=True)
        return (qs.order_by('supplier_name', 'pk'),
                lambda s: {'id': str(s.id), 'label': s.supplier_name}, ['supplier_name'])

    def _accounts(self, company_id):
        """Postable accounts: the non-vendor debit account and the AIT withholding account."""
        from accounting.models import Account
        qs = Account.objects.filter(company__id=company_id, is_active=True, is_header=False)
        return (qs.order_by('code', 'pk'),
                lambda a: {'id': str(a.id), 'label': f"{a.code} — {a.name}".strip(' —'),
                           'code': a.code, 'account_type': a.account_type},
                ['code', 'name'])

    def _cost_centers(self, company_id):
        from cost_center.models import CostCenter
        qs = CostCenter.objects.filter(company__id=company_id, is_active=True)
        return (qs.order_by('cost_center_name', 'pk'),
                lambda c: {'id': str(c.id), 'label': c.cost_center_name, 'short_name': c.short_name},
                ['cost_center_name', 'short_name'])

    def _cheques(self, company_id):
        """For a cheque payment: release() issues a DRAFT leaf. ``bank_account`` narrows."""
        from accounting.cheque_management.models import Cheque, ChequeDirection, ChequeStatus

        def row(ch):
            label = f"{ch.cheque_number} — {ch.amount}".strip(' —')
            if ch.payee_name:
                label = f"{label} ({ch.payee_name})"
            return {'id': str(ch.id), 'label': label, 'cheque_number': ch.cheque_number,
                    'amount': str(ch.amount)}

        qs = Cheque.objects.filter(
            company__id=company_id, direction=ChequeDirection.ISSUED, status=ChequeStatus.DRAFT)
        bank_account = self.request.query_params.get('bank_account')
        if bank_account:
            qs = qs.filter(bank_account_id=bank_account)
        return qs.order_by('-cheque_date', 'pk'), row, ['cheque_number', 'payee_name']

    def _cheque_books(self, company_id):
        """Active cheque books that still have an available leaf (``bank_account`` narrows).
        The payment create form picks a book; the backend consumes its next leaf."""
        from django.db.models import Count
        from accounting.cheque_management.models import ChequeBook, ChequeBookStatus, ChequeLeafStatus
        qs = ChequeBook.objects.filter(
            status=ChequeBookStatus.ACTIVE, bank_account__company__id=company_id)
        bank_account = self.request.query_params.get('bank_account')
        if bank_account:
            qs = qs.filter(bank_account_id=bank_account)
        qs = qs.annotate(available_leaves=Count(
            'leaves', filter=Q(leaves__status=ChequeLeafStatus.AVAILABLE))).filter(available_leaves__gt=0)
        return (qs.order_by('-created_at', 'pk'),
                lambda b: {
                    'id': str(b.id),
                    'label': f"{b.cheque_book_no} — {b.available_leaves} leaf(s) left",
                    'cheque_book_no': b.cheque_book_no,
                    'available_leaves': b.available_leaves,
                    'bank_account': str(b.bank_account_id),
                },
                ['cheque_book_no', 'cheque_book_name'])

    def _purchase_orders(self, company_id):
        """The supplier's live POs with the value not yet billed or advanced (the advance cap)."""
        from procurement.purchase_order.models import PurchaseOrder
        from procurement.vendor_advance.utils.vendor_advance_service import VendorAdvanceService
        supplier = self.request.query_params.get('supplier')
        if not supplier:
            raise ValidationError('supplier is required.')

        def row(po):
            headroom = VendorAdvanceService.po_unbilled_value(
                po, exclude_payment_id=self.request.query_params.get('exclude_payment'))
            return {'id': str(po.pk), 'label': f"{po.po_no} — {po.grand_total}",
                    'po_no': po.po_no, 'grand_total': str(po.grand_total),
                    'headroom': str(headroom),
                    'advance_recovery_percent': str(po.advance_recovery_percent or '')}

        qs = PurchaseOrder.objects.filter(company__id=company_id, supplier_id=supplier).exclude(
            status__in=('CANCELLED', 'REJECTED', 'DRAFT', 'PENDING_APPROVAL'))
        return qs.order_by('-created_at', 'pk'), row, ['po_no']

    def _employees(self, company_id):
        """Employees of this company, for the payee of an EMPLOYEE payment."""
        from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
        company = CompanyModelSnapShot.objects.filter(pk=company_id).first()
        if company is None:
            raise ValidationError('Company not found.')
        qs = EmployeeModelSnapshot.objects.filter(company_reference_id=company.reference_id)
        return (qs.order_by('employee_full_name', 'pk'),
                lambda e: {'id': e.employee_id, 'label': f'{e.employee_full_name} ({e.employee_id})',
                           'employee_id': e.employee_id, 'employee_full_name': e.employee_full_name},
                ['employee_full_name', 'employee_id'])

    def _employee_purchase_orders(self, company_id):
        """Employee-settled purchases (the payment's PO link); ``employee`` narrows to one buyer."""
        from procurement.purchase_order.models import PurchaseOrder
        qs = PurchaseOrder.objects.filter(
            company__id=company_id, settlement_mode='EMPLOYEE',
        ).exclude(status__in=('CANCELLED', 'REJECTED', 'DRAFT'))
        employee_id = self.request.query_params.get('employee')
        if employee_id:
            qs = qs.filter(settlement_employee__employee_id=employee_id)
        return (qs.order_by('-created_at', 'pk'),
                lambda po: {'id': str(po.pk), 'label': f'{po.po_no} — {po.grand_total}',
                            'po_no': po.po_no, 'grand_total': str(po.grand_total), 'status': po.status},
                ['po_no'])

    def _projects(self, company_id):
        """Required analysis dimension on a cheque. A project's company is its type's."""
        from project_management.models import Project
        qs = Project.objects.filter(project_type__company__id=company_id)
        return (qs.order_by('project_name', 'pk'),
                lambda p: {'id': p.project_code, 'label': p.project_name or p.project_code,
                           'project_code': p.project_code},
                ['project_name', 'project_code'])

    PICKERS = ('bank_accounts', 'suppliers', 'accounts', 'cost_centers', 'cheques', 'cheque_books',
               'purchase_orders', 'employees', 'employee_purchase_orders', 'projects')

    def options(self, picker):
        """The first matches of one picker, for ``lookups/<resource>/``."""
        queryset, row, search_fields = getattr(self, f'_{picker}')(self._require_company())
        search = self._search()
        if search:
            matches = Q()
            for field in search_fields:
                matches |= Q(**{f'{field}__icontains': search})
            queryset = queryset.filter(matches)
        return [row(obj) for obj in queryset[:_LIMIT]]

    def utility_information(self):
        """
        ``payment/utils/`` on the MetadataBuilder contract: ``?static=true`` -> choices and
        ``companies``; ``?<picker>=true`` -> one paged block with the same rows as its
        ``lookups/<resource>/``; ``?employee_balance=true&employee=`` -> that single figure.
        """
        from accounting.payment_management.models import PaymentMethod, PaymentStatus, PaymentType
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('payment_types', PaymentType.choices)
            builder.add_choices('payment_methods', PaymentMethod.choices)
            builder.add_choices('payment_statuses', PaymentStatus.choices)
            builder.add_companies(self._user_companies)
        for picker in self.PICKERS:
            if builder.wants(picker):
                queryset, row, search_fields = getattr(self, f'_{picker}')(builder.require_accessible_company())
                builder.add_page(picker, queryset, lambda objs, row=row: [row(obj) for obj in objs], search_fields)
        if builder.wants('employee_balance'):
            builder.add_value('employee_balance', self.employee_balance(builder.require_accessible_company()))
        return builder.build()

    # ---- an employee's balance on the employee purchase account ----
    def employee_balance(self, company_id=None):
        """What the company owes the buyer, or the advance they still hold.

        The employee purchase account is a running balance, not open-item
        matched: a debit balance means the employee is holding company money, a
        credit balance means the company owes them.
        """
        from django.db.models import Sum
        from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
        from accounting.models import JournalLine
        from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
            get_employee_subsidiary,
        )
        from procurement.purchase_payable.models import ProcurementAccountingConfig

        company_id = company_id or self._require_company()
        employee_id = self.request.query_params.get('employee')
        if not employee_id:
            raise ValidationError('employee is required.')
        company = CompanyModelSnapShot.objects.filter(pk=company_id).first()
        if company is None:
            raise ValidationError('Company not found.')
        employee = EmployeeModelSnapshot.objects.filter(
            employee_id=employee_id, company_reference_id=company.reference_id,
        ).order_by('-created_at').first()
        if employee is None:
            raise ValidationError('Employee not found in this company.')

        config = ProcurementAccountingConfig.objects.filter(company=company).first()
        account = config.employee_purchase_account if config else None
        if account is None:
            return {
                'account': None, 'net_balance': '0.000', 'company_owes_employee': False,
                'employee_holds_advance': False, 'amount_to_settle': '0.000',
                'note': 'No employee purchase account is configured for this company.',
            }

        try:
            entity = get_employee_subsidiary(company, employee)
        except ValidationError:
            entity = None
        debit = credit = Decimal('0')
        if entity is not None:
            agg = JournalLine.objects.filter(
                entry__company=company, entry__status='POSTED',
                account=account, subsidiary_entity=entity,
            ).aggregate(dr=Sum('debit'), cr=Sum('credit'))
            debit = agg['dr'] or Decimal('0')
            credit = agg['cr'] or Decimal('0')
        net = debit - credit
        return {
            'account': {'id': str(account.pk), 'code': account.code, 'name': account.name},
            'employee': {'employee_id': employee.employee_id,
                         'employee_full_name': employee.employee_full_name},
            'total_debit': str(debit), 'total_credit': str(credit),
            'net_balance': str(net),
            'employee_holds_advance': net > 0,
            'company_owes_employee': net < 0,
            'amount_to_settle': str(abs(net)),
        }


class PaymentLookupViewSet(viewsets.ViewSet):
    """Read-only picker sources for the payment create form (payment-management scoped)."""

    @property
    def utils(self):
        return PaymentLookupUtils(self.request)

    def _respond(self, fn, label):
        try:
            return Response({'results': fn()}, status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching {label} lookup. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='companies', permission_classes=[IsAuthenticated])
    def companies(self, request):
        return self._respond(lambda: self.utils.companies(), 'companies')

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='bank-accounts', permission_classes=[IsAuthenticated])
    def bank_accounts(self, request):
        return self._respond(lambda: self.utils.options('bank_accounts'), 'bank-accounts')

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='suppliers', permission_classes=[IsAuthenticated])
    def suppliers(self, request):
        return self._respond(lambda: self.utils.options('suppliers'), 'suppliers')

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='accounts', permission_classes=[IsAuthenticated])
    def accounts(self, request):
        return self._respond(lambda: self.utils.options('accounts'), 'accounts')

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='cost-centers', permission_classes=[IsAuthenticated])
    def cost_centers(self, request):
        return self._respond(lambda: self.utils.options('cost_centers'), 'cost-centers')

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='cheques', permission_classes=[IsAuthenticated])
    def cheques(self, request):
        return self._respond(lambda: self.utils.options('cheques'), 'cheques')

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='cheque-books', permission_classes=[IsAuthenticated])
    def cheque_books(self, request):
        return self._respond(lambda: self.utils.options('cheque_books'), 'cheque-books')

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='purchase-orders', permission_classes=[IsAuthenticated])
    def purchase_orders(self, request):
        return self._respond(lambda: self.utils.options('purchase_orders'), 'purchase-orders')

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='employees', permission_classes=[IsAuthenticated])
    def employees(self, request):
        return self._respond(lambda: self.utils.options('employees'), 'employees')

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='employee-purchase-orders',
            permission_classes=[IsAuthenticated])
    def employee_purchase_orders(self, request):
        return self._respond(lambda: self.utils.options('employee_purchase_orders'),
                             'employee-purchase-orders')

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='employee-balance', permission_classes=[IsAuthenticated])
    def employee_balance(self, request):
        """Not a list: the single balance figure the payment form shows as a hint."""
        try:
            return Response(self.utils.employee_balance(), status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error fetching employee balance. {flatten_error(e)}", exc_info=True)
            return Response({'error': f"Unexpected error. {flatten_error(e)}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='projects', permission_classes=[IsAuthenticated])
    def projects(self, request):
        return self._respond(lambda: self.utils.options('projects'), 'projects')
