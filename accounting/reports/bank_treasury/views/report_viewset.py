"""
Bank & Treasury reporting — read-only, all figures derived from the ledger and live
document state. No new models; queries over JournalLine + module records.
"""
import logging
from decimal import Decimal

from django.db.models import Sum, DecimalField
from django.db.models.functions import Coalesce
from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error

from accounting.models import JournalLine
from accounting.bank_management.models import BankAccount
from accounting.bank_management.utils.bank_account_service import BankAccountService
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.company_scope import scoped_get

logger = logging.getLogger(__name__)
ZERO = Decimal("0")
POSTED = ['POSTED', 'REVERSED']


class BankTreasuryReportViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    # ── Operational ────────────────────────────────────────────────────────────
    @require_hrm_permission('accounting-reports', 'view')
    @action(detail=False, methods=['GET'], url_path='bank-book')
    def bank_book(self, request):
        """Ledger movement on a bank account with running balance."""
        try:
            acc = scoped_get(request, BankAccount, pk=request.query_params['bank_account'])
        except BankAccount.DoesNotExist:
            return Response({'error': 'Bank account not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        qs = JournalLine.objects.filter(
            entry__status__in=POSTED, account_id=acc.tagged_ledger_account_id,
        ).select_related('entry').order_by('entry__date', 'entry__doc_no')
        if request.query_params.get('date_from'):
            qs = qs.filter(entry__date__gte=request.query_params['date_from'])
        if request.query_params.get('date_to'):
            qs = qs.filter(entry__date__lte=request.query_params['date_to'])
        running = ZERO
        rows = []
        for ln in qs:
            running += (ln.debit or ZERO) - (ln.credit or ZERO)
            rows.append({'date': ln.entry.date.isoformat(), 'doc_no': ln.entry.doc_no,
                         'narration': ln.description, 'debit': str(ln.debit), 'credit': str(ln.credit),
                         'balance': str(running)})
        return Response({'bank_account': str(acc.pk), 'account_number': acc.account_number,
                         'closing_balance': str(running), 'rows': rows})

    @require_hrm_permission('accounting-reports', 'view')
    @action(detail=False, methods=['GET'], url_path='bank-balance-summary')
    def bank_balance_summary(self, request):
        svc = BankAccountService()
        qs = BankAccount.objects.filter(is_active=True)
        if request.query_params.get('company'):
            qs = qs.filter(company_id=request.query_params['company'])
        rows = [{'bank_account': str(a.pk), 'account_number': a.account_number,
                 'bank': a.bank.name, 'balance': str(svc.get_gl_balance(a))} for a in qs]
        total = sum((Decimal(r['balance']) for r in rows), ZERO)
        return Response({'total': str(total), 'accounts': rows})

    # ── Reconciliation ─────────────────────────────────────────────────────────
    @require_hrm_permission('accounting-reports', 'view')
    @action(detail=False, methods=['GET'], url_path='outstanding-cheques')
    def outstanding_cheques(self, request):
        from accounting.cheque_management.models import Cheque, ChequeDirection, ChequeStatus
        qs = Cheque.objects.filter(direction=ChequeDirection.ISSUED,
                                   status__in=[ChequeStatus.ISSUED, ChequeStatus.PRESENTED])
        if request.query_params.get('company'):
            qs = qs.filter(company_id=request.query_params['company'])
        rows = [{'cheque_number': c.cheque_number, 'amount': str(c.amount), 'status': c.status,
                 'payee': c.payee_name, 'cheque_date': c.cheque_date.isoformat()} for c in qs]
        return Response({'count': len(rows), 'total': str(sum((Decimal(r['amount']) for r in rows), ZERO)),
                         'rows': rows})

    @require_hrm_permission('accounting-reports', 'view')
    @action(detail=False, methods=['GET'], url_path='deposits-in-transit')
    def deposits_in_transit(self, request):
        from accounting.cheque_management.models import Cheque, ChequeDirection, ChequeStatus
        qs = Cheque.objects.filter(direction=ChequeDirection.RECEIVED,
                                   status__in=[ChequeStatus.RECEIVED, ChequeStatus.DEPOSITED])
        if request.query_params.get('company'):
            qs = qs.filter(company_id=request.query_params['company'])
        rows = [{'cheque_number': c.cheque_number, 'amount': str(c.amount), 'status': c.status,
                 'drawer': c.drawer_name, 'cheque_date': c.cheque_date.isoformat()} for c in qs]
        return Response({'count': len(rows), 'total': str(sum((Decimal(r['amount']) for r in rows), ZERO)),
                         'rows': rows})

    # ── Loans ──────────────────────────────────────────────────────────────────
    @require_hrm_permission('accounting-reports', 'view')
    @action(detail=False, methods=['GET'], url_path='outstanding-loans')
    def outstanding_loans(self, request):
        from accounting.loan_management.models import LoanAccount, LoanStatus
        qs = LoanAccount.objects.filter(status__in=[LoanStatus.ACTIVE, LoanStatus.DEFAULTED])
        if request.query_params.get('company'):
            qs = qs.filter(company_id=request.query_params['company'])
        rows = [{'reference_no': l.reference_no, 'principal': str(l.principal),
                 'outstanding_principal': str(l.outstanding_principal),
                 'accrued_interest': str(l.accrued_interest), 'status': l.status} for l in qs]
        return Response({'count': len(rows), 'rows': rows})

    # ── Trade finance ──────────────────────────────────────────────────────────
    @require_hrm_permission('accounting-reports', 'view')
    @action(detail=False, methods=['GET'], url_path='open-lc-register')
    def open_lc_register(self, request):
        from accounting.trade_finance.models import LetterOfCredit, LCStatus
        qs = LetterOfCredit.objects.exclude(status__in=[LCStatus.CLOSED, LCStatus.CANCELLED, LCStatus.EXPIRED])
        if request.query_params.get('company'):
            qs = qs.filter(company_id=request.query_params['company'])
        rows = [{'lc_no': lc.lc_no, 'beneficiary': lc.beneficiary_name, 'amount': str(lc.amount),
                 'margin_amount': str(lc.margin_amount), 'status': lc.status,
                 'expiry_date': lc.expiry_date.isoformat() if lc.expiry_date else None} for lc in qs]
        liability = sum((Decimal(r['amount']) - Decimal(r['margin_amount']) for r in rows), ZERO)
        return Response({'count': len(rows), 'lc_liability': str(liability), 'rows': rows})

    @require_hrm_permission('accounting-reports', 'view')
    @action(detail=False, methods=['GET'], url_path='active-guarantees')
    def active_guarantees(self, request):
        from accounting.trade_finance.models import BankGuarantee, BGStatus
        qs = BankGuarantee.objects.filter(status__in=[BGStatus.ISSUED, BGStatus.AMENDED, BGStatus.CLAIMED])
        if request.query_params.get('company'):
            qs = qs.filter(company_id=request.query_params['company'])
        if request.query_params.get('expiring_before'):
            qs = qs.filter(expiry_date__lte=request.query_params['expiring_before'])
        rows = [{'bg_no': g.bg_no, 'bg_type': g.bg_type, 'beneficiary': g.beneficiary_name,
                 'amount': str(g.amount), 'status': g.status,
                 'expiry_date': g.expiry_date.isoformat() if g.expiry_date else None} for g in qs]
        return Response({'count': len(rows), 'rows': rows})
