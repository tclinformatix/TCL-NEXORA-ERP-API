"""
Cash position — all figures derived from the ledger and live document state.
available = GL balance − active restricted cash.

Under the direct method, issuing an outgoing cheque already credits Bank GL, so uncleared
cheques are ALREADY excluded from the GL balance — subtracting them again would double-count.
`outstanding_cheques` is still reported as an informational bank-reconciliation memo (derived
from cheque status), but it is not deducted from `available`.
"""

from decimal import Decimal

from django.db.models import Sum, DecimalField
from django.db.models.functions import Coalesce

from accounting.bank_management.models import BankAccount
from accounting.bank_management.utils.bank_account_service import BankAccountService
from accounting.cash_management.models import RestrictedCashTag

ZERO = Decimal("0")


class CashPositionService:

    def __init__(self):
        self._accounts = BankAccountService()

    def _restricted(self, bank_account):
        return RestrictedCashTag.objects.filter(
            bank_account=bank_account, is_active=True).aggregate(
            s=Coalesce(Sum('amount'), ZERO, output_field=DecimalField()))['s']

    def _outstanding_cheques(self, bank_account):
        from accounting.cheque_management.models import Cheque, ChequeDirection, ChequeStatus
        return Cheque.objects.filter(
            bank_account=bank_account, direction=ChequeDirection.ISSUED,
            status__in=[ChequeStatus.ISSUED, ChequeStatus.PRESENTED]).aggregate(
            s=Coalesce(Sum('amount'), ZERO, output_field=DecimalField()))['s']

    def bank_position(self, bank_account, as_of=None):
        gl = self._accounts.get_gl_balance(bank_account, as_of=as_of)
        restricted = self._restricted(bank_account)
        # Informational only — the direct method already excludes issued cheques from `gl`,
        # so this is NOT subtracted from `available` (that would double-count).
        outstanding = self._outstanding_cheques(bank_account)
        available = gl - restricted
        return {
            'bank_account': str(bank_account.pk),
            'account_number': bank_account.account_number,
            'gl_balance': str(gl),
            'restricted': str(restricted),
            'outstanding_cheques': str(outstanding),
            'available': str(available),
        }

    def company_position(self, company, as_of=None):
        accounts = BankAccount.objects.filter(company=company, is_active=True)
        rows = [self.bank_position(a, as_of) for a in accounts]
        totals = {
            'gl_balance': sum((Decimal(r['gl_balance']) for r in rows), ZERO),
            'restricted': sum((Decimal(r['restricted']) for r in rows), ZERO),
            'outstanding_cheques': sum((Decimal(r['outstanding_cheques']) for r in rows), ZERO),
            'available': sum((Decimal(r['available']) for r in rows), ZERO),
        }
        return {'company': str(company.pk), 'as_of': as_of, 'accounts': rows,
                'totals': {k: str(v) for k, v in totals.items()}}

    def group_position(self, companies, as_of=None):
        per_company = [self.company_position(c, as_of) for c in companies]
        grand = sum((Decimal(c['totals']['available']) for c in per_company), ZERO)
        return {'as_of': as_of, 'companies': per_company, 'group_available': str(grand)}

    def concentration(self, company, as_of=None):
        """Rank accounts by available balance (idle-cash concentration analysis)."""
        rows = self.company_position(company, as_of)['accounts']
        rows.sort(key=lambda r: Decimal(r['available']), reverse=True)
        return rows
