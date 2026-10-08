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

    # ---- bank accounts (the debit cash leg — company is derived from it) ----
    def bank_accounts(self):
        from accounting.bank_management.models import BankAccount, BankAccountStatus
        company_id = self._require_company()
        qs = BankAccount.objects.select_related('bank', 'currency').filter(
            company__id=company_id, status=BankAccountStatus.ACTIVE)
        search = self._search()
        if search:
            qs = qs.filter(Q(account_number__icontains=search) | Q(account_name__icontains=search) |
                           Q(bank__name__icontains=search))
        qs = qs.order_by('account_name', 'account_number')[:_LIMIT]
        out = []
        for b in qs:
            bank_name = getattr(getattr(b, 'bank', None), 'name', '') or ''
            label = f"{bank_name} — {b.account_number}".strip(' —')
            if b.account_name:
                label = f"{label} ({b.account_name})"
            out.append({
                'id': str(b.id), 'label': label, 'account_number': b.account_number,
                'currency': getattr(b.currency, 'code', None),
                'currency_id': str(b.currency_id) if b.currency_id else None,
            })
        return out

    # ---- vendors / suppliers (vendor payments) ----
    def suppliers(self):
        from supplier_management.models import Vendor
        company_id = self._require_company()
        qs = Vendor.objects.filter(company__id=company_id, is_active=True)
        search = self._search()
        if search:
            qs = qs.filter(supplier_name__icontains=search)
        qs = qs.order_by('supplier_name')[:_LIMIT]
        return [{'id': str(s.id), 'label': s.supplier_name} for s in qs]

    # ---- chart of accounts (non-vendor debit account + AIT withholding account) ----
    def accounts(self):
        from accounting.models import Account
        company_id = self._require_company()
        qs = Account.objects.filter(company__id=company_id, is_active=True, is_header=False)
        search = self._search()
        if search:
            qs = qs.filter(Q(code__icontains=search) | Q(name__icontains=search))
        qs = qs.order_by('code')[:_LIMIT]
        return [{'id': str(a.id), 'label': f"{a.code} — {a.name}".strip(' —'),
                 'code': a.code, 'account_type': a.account_type} for a in qs]

    # ---- cost centers (GL analysis dimension) ----
    def cost_centers(self):
        from cost_center.models import CostCenter
        company_id = self._require_company()
        qs = CostCenter.objects.filter(company__id=company_id, is_active=True)
        search = self._search()
        if search:
            qs = qs.filter(Q(cost_center_name__icontains=search) | Q(short_name__icontains=search))
        qs = qs.order_by('cost_center_name')[:_LIMIT]
        return [{'id': str(c.id), 'label': c.cost_center_name, 'short_name': c.short_name} for c in qs]

    # ---- cheques (only when payment_method == CHEQUE; release() issues a DRAFT leaf) ----
    def cheques(self):
        from accounting.cheque_management.models import Cheque, ChequeDirection, ChequeStatus
        company_id = self._require_company()
        qs = Cheque.objects.filter(
            company__id=company_id, direction=ChequeDirection.ISSUED, status=ChequeStatus.DRAFT)
        bank_account = self.request.query_params.get('bank_account')
        if bank_account:
            qs = qs.filter(bank_account_id=bank_account)
        search = self._search()
        if search:
            qs = qs.filter(Q(cheque_number__icontains=search) | Q(payee_name__icontains=search))
        qs = qs.order_by('-cheque_date')[:_LIMIT]
        out = []
        for ch in qs:
            label = f"{ch.cheque_number} — {ch.amount}".strip(' —')
            if ch.payee_name:
                label = f"{label} ({ch.payee_name})"
            out.append({'id': str(ch.id), 'label': label, 'cheque_number': ch.cheque_number,
                        'amount': str(ch.amount)})
        return out

    # ---- cheque books (inline cheque creation for a cheque payment) ----
    def cheque_books(self):
        """Active cheque books for a bank account that still have an available leaf.
        The payment create form picks a book; the backend consumes its next leaf."""
        from accounting.cheque_management.models import (
            ChequeBook, ChequeLeaf, ChequeBookStatus, ChequeLeafStatus,
        )
        company_id = self._require_company()
        bank_account = self.request.query_params.get('bank_account')
        qs = ChequeBook.objects.select_related('bank_account').filter(
            status=ChequeBookStatus.ACTIVE, bank_account__company__id=company_id)
        if bank_account:
            qs = qs.filter(bank_account_id=bank_account)
        search = self._search()
        if search:
            qs = qs.filter(Q(cheque_book_no__icontains=search) | Q(cheque_book_name__icontains=search))
        # Counted in the same query rather than one count per book.
        from django.db.models import Count
        qs = qs.annotate(available_leaves=Count(
            'leaves', filter=Q(leaves__status=ChequeLeafStatus.AVAILABLE)))
        out = []
        for b in qs.order_by('-created_at')[:_LIMIT]:
            available = b.available_leaves
            if available <= 0:
                continue  # no leaf to write a cheque on
            out.append({
                'id': str(b.id),
                'label': f"{b.cheque_book_no} — {available} leaf(s) left",
                'cheque_book_no': b.cheque_book_no,
                'available_leaves': available,
                'bank_account': str(b.bank_account_id),
            })
        return out

    # ---- purchase orders of a supplier (an advance may be tied to one) ----
    def purchase_orders(self):
        """The supplier's live POs with the value not yet billed or advanced (the advance cap)."""
        from procurement.purchase_order.models import PurchaseOrder
        from procurement.vendor_advance.utils.vendor_advance_service import VendorAdvanceService
        company_id = self._require_company()
        supplier = self.request.query_params.get('supplier')
        if not supplier:
            raise ValidationError('supplier is required.')
        qs = PurchaseOrder.objects.filter(company__id=company_id, supplier_id=supplier).exclude(
            status__in=('CANCELLED', 'REJECTED', 'DRAFT', 'PENDING_APPROVAL'))
        search = self._search()
        if search:
            qs = qs.filter(po_no__icontains=search)
        out = []
        for po in qs.order_by('-created_at')[:_LIMIT]:
            headroom = VendorAdvanceService.po_unbilled_value(
                po, exclude_payment_id=self.request.query_params.get('exclude_payment'))
            out.append({'id': str(po.pk), 'label': f"{po.po_no} — {po.grand_total}",
                        'po_no': po.po_no, 'grand_total': str(po.grand_total),
                        'headroom': str(headroom),
                        'advance_recovery_percent': str(po.advance_recovery_percent or '')})
        return out

    # ---- employees (payee of an EMPLOYEE payment) ----
    def employees(self):
        """Employees of this company, for the payee picker."""
        from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
        company_id = self._require_company()
        company = CompanyModelSnapShot.objects.filter(pk=company_id).first()
        if company is None:
            raise ValidationError('Company not found.')
        qs = EmployeeModelSnapshot.objects.filter(company_reference_id=company.reference_id)
        search = self._search()
        if search:
            qs = qs.filter(
                Q(employee_full_name__icontains=search) | Q(employee_id__icontains=search)
            )
        qs = qs.order_by('employee_full_name')[:_LIMIT]
        return [
            {'id': e.employee_id, 'label': f'{e.employee_full_name} ({e.employee_id})',
             'employee_id': e.employee_id, 'employee_full_name': e.employee_full_name}
            for e in qs
        ]

    # ---- an employee's balance on the employee purchase account ----
    def employee_balance(self):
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

        company_id = self._require_company()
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

    # ---- employee-settled purchases of one employee (payment PO link) ----
    def employee_purchase_orders(self):
        from procurement.purchase_order.models import PurchaseOrder
        company_id = self._require_company()
        employee_id = self.request.query_params.get('employee')
        qs = PurchaseOrder.objects.filter(
            company__id=company_id, settlement_mode='EMPLOYEE',
        ).exclude(status__in=('CANCELLED', 'REJECTED', 'DRAFT'))
        if employee_id:
            qs = qs.filter(settlement_employee__employee_id=employee_id)
        search = self._search()
        if search:
            qs = qs.filter(po_no__icontains=search)
        return [
            {'id': str(po.pk), 'label': f'{po.po_no} — {po.grand_total}',
             'po_no': po.po_no, 'grand_total': str(po.grand_total), 'status': po.status}
            for po in qs.order_by('-created_at')[:_LIMIT]
        ]

    # ---- projects (required analysis dimension on a Cheque) ----
    def projects(self):
        from project_management.models import Project
        self._require_company()  # scope guard only; Project has no company FK
        qs = Project.objects.all()
        search = self._search()
        if search:
            qs = qs.filter(Q(project_name__icontains=search) | Q(project_code__icontains=search))
        qs = qs.order_by('project_name')[:_LIMIT]
        return [{'id': p.project_code, 'label': p.project_name or p.project_code,
                 'project_code': p.project_code} for p in qs]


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
        return self._respond(lambda: self.utils.bank_accounts(), 'bank-accounts')

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='suppliers', permission_classes=[IsAuthenticated])
    def suppliers(self, request):
        return self._respond(lambda: self.utils.suppliers(), 'suppliers')

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='accounts', permission_classes=[IsAuthenticated])
    def accounts(self, request):
        return self._respond(lambda: self.utils.accounts(), 'accounts')

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='cost-centers', permission_classes=[IsAuthenticated])
    def cost_centers(self, request):
        return self._respond(lambda: self.utils.cost_centers(), 'cost-centers')

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='cheques', permission_classes=[IsAuthenticated])
    def cheques(self, request):
        return self._respond(lambda: self.utils.cheques(), 'cheques')

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='cheque-books', permission_classes=[IsAuthenticated])
    def cheque_books(self, request):
        return self._respond(lambda: self.utils.cheque_books(), 'cheque-books')

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='purchase-orders', permission_classes=[IsAuthenticated])
    def purchase_orders(self, request):
        return self._respond(lambda: self.utils.purchase_orders(), 'purchase-orders')

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='employees', permission_classes=[IsAuthenticated])
    def employees(self, request):
        return self._respond(lambda: self.utils.employees(), 'employees')

    @require_hrm_permission('payment-management', 'view')
    @action(detail=False, methods=['GET'], url_path='employee-purchase-orders',
            permission_classes=[IsAuthenticated])
    def employee_purchase_orders(self, request):
        return self._respond(lambda: self.utils.employee_purchase_orders(),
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
        return self._respond(lambda: self.utils.projects(), 'projects')
