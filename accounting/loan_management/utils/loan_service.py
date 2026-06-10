"""
Loan management — equal-principal schedule, disbursement, interest accrual, repayment.

Disburse: Dr Bank / Cr Loan liability                 (LOAN_DISBURSEMENT bank txn)
Accrue:   Dr Interest expense / Cr Loan liability      (no cash)
Repay:    Dr Loan liability / Cr Bank                  (LOAN_PAYMENT bank txn; clears accrued interest then principal)
"""

from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.core.exceptions import ValidationError

from accounting.bank_management.models import BankAccount, BankTransactionType
from accounting.bank_management.utils.bank_transaction_service import BankTransactionService
from accounting.bank_management.utils.config_resolver import get_treasury_config, resolve_bank_journal, get_default_cost_center
from accounting.bank_management.utils.posting_common import post_entry_lines, to_date

from accounting.loan_management.models import (
    LoanAccount, LoanRepaymentSchedule, LoanInterestAccrual, LoanStatus,
)

Q = Decimal("0.001")


class LoanService:

    def __init__(self):
        self._txn = BankTransactionService()

    @transaction.atomic
    def create_loan(self, payload, employee=None) -> LoanAccount:
        bank_account = BankAccount.objects.get(pk=payload['bank_account'])
        loan = LoanAccount.objects.create(
            company=bank_account.company or bank_account.bank.company,
            lender_subsidiary_entity_id=payload.get('lender_subsidiary_entity'),
            lender_name=payload.get('lender_name', ''),
            principal=Decimal(str(payload['principal'])), rate=Decimal(str(payload['rate'])),
            rate_type=payload.get('rate_type', 'FIXED'), disbursement_date=payload['disbursement_date'],
            tenor_months=int(payload['tenor_months']), bank_account=bank_account,
            currency_id=payload.get('currency') or bank_account.currency_id,
            gl_loan_liability_account_id=payload['gl_loan_liability_account'],
            gl_interest_expense_account_id=payload['gl_interest_expense_account'],
            cost_center_id=payload.get('cost_center'),
            outstanding_principal=Decimal(str(payload['principal'])), status=LoanStatus.DRAFT,
            created_by=employee)
        self._generate_schedule(loan)
        return loan

    def _generate_schedule(self, loan):
        loan.schedule.filter(paid=False).delete()
        n = loan.tenor_months
        principal_each = (loan.outstanding_principal / n).quantize(Q, rounding=ROUND_HALF_UP)
        monthly_rate = loan.rate / Decimal("100") / Decimal("12")
        balance = loan.outstanding_principal
        start = to_date(loan.disbursement_date)
        rows = []
        for i in range(1, n + 1):
            principal = principal_each if i < n else balance  # last installment clears rounding
            interest = (balance * monthly_rate).quantize(Q, rounding=ROUND_HALF_UP)
            due = start + timedelta(days=30 * i)
            rows.append(LoanRepaymentSchedule(loan=loan, seq=i, due_date=due,
                                              principal_due=principal, interest_due=interest))
            balance -= principal
        LoanRepaymentSchedule.objects.bulk_create(rows)

    @transaction.atomic
    def approve(self, loan, employee=None):
        if loan.status != LoanStatus.DRAFT:
            raise ValidationError("Only DRAFT loans can be approved.")
        loan.status = LoanStatus.APPROVED
        loan.save(update_fields=['status'])
        return loan

    @transaction.atomic
    def disburse(self, loan, employee=None):
        if loan.status != LoanStatus.APPROVED:
            raise ValidationError("Only APPROVED loans can be disbursed.")
        txn = self._txn.create_draft({
            'bank_account': str(loan.bank_account.pk), 'txn_type': BankTransactionType.LOAN_DISBURSEMENT,
            'txn_date': to_date(loan.disbursement_date).isoformat(), 'amount': str(loan.principal),
            'counterparty_account': str(loan.gl_loan_liability_account_id), 'currency': loan.currency_id,
            'subsidiary_entity': loan.lender_subsidiary_entity_id, 'cost_center': loan.cost_center_id,
            'narration': f"Loan disbursement {loan.reference_no}"}, employee)
        self._txn.submit(txn, employee)
        self._txn.post(txn, employee)
        loan.disbursement_journal_entry = txn.journal_entry
        loan.status = LoanStatus.ACTIVE
        loan.save(update_fields=['disbursement_journal_entry', 'status'])
        return loan

    @transaction.atomic
    def accrue(self, loan, as_of, employee=None):
        if loan.status != LoanStatus.ACTIVE:
            raise ValidationError("Only ACTIVE loans accrue interest.")
        last = loan.accruals.order_by('-accrual_date').first()
        from_date = to_date(last.accrual_date) if last else to_date(loan.disbursement_date)
        days = (to_date(as_of) - from_date).days
        if days <= 0:
            raise ValidationError("No interest accrued for this period.")
        amount = (loan.outstanding_principal * loan.rate / Decimal("100") / Decimal("365") * days
                  ).quantize(Q, rounding=ROUND_HALF_UP)
        cfg = get_treasury_config(loan.company)
        cc = loan.cost_center or get_default_cost_center(loan.company, cfg)
        entry = post_entry_lines(
            company=loan.company, journal=resolve_bank_journal(cfg), date=as_of,
            currency=loan.currency, narration=f"Loan interest accrual {loan.reference_no}",
            reference=loan.reference_no, cost_center=cc, source_obj=loan, external_tag="LOANACR",
            lines=[{'account': loan.gl_interest_expense_account, 'debit': amount},
                   {'account': loan.gl_loan_liability_account, 'credit': amount,
                    'subsidiary_entity': loan.lender_subsidiary_entity}])
        loan.accrued_interest = (loan.accrued_interest or Decimal("0")) + amount
        loan.save(update_fields=['accrued_interest'])
        LoanInterestAccrual.objects.create(loan=loan, accrual_date=to_date(as_of), amount=amount,
                                           journal_entry=entry)
        return entry

    @transaction.atomic
    def repay(self, loan, amount, pay_date=None, employee=None):
        if loan.status not in (LoanStatus.ACTIVE, LoanStatus.DEFAULTED):
            raise ValidationError("Only ACTIVE/DEFAULTED loans can be repaid.")
        amount = Decimal(str(amount))
        txn = self._txn.create_draft({
            'bank_account': str(loan.bank_account.pk), 'txn_type': BankTransactionType.LOAN_PAYMENT,
            'txn_date': to_date(pay_date or loan.disbursement_date).isoformat(), 'amount': str(amount),
            'counterparty_account': str(loan.gl_loan_liability_account_id), 'currency': loan.currency_id,
            'subsidiary_entity': loan.lender_subsidiary_entity_id, 'cost_center': loan.cost_center_id,
            'narration': f"Loan repayment {loan.reference_no}"}, employee)
        self._txn.submit(txn, employee)
        self._txn.post(txn, employee)
        # allocate to accrued interest first, then principal
        interest_part = min(amount, loan.accrued_interest or Decimal("0"))
        principal_part = amount - interest_part
        loan.accrued_interest = (loan.accrued_interest or Decimal("0")) - interest_part
        loan.outstanding_principal = max(Decimal("0"), loan.outstanding_principal - principal_part)
        # mark earliest unpaid schedule rows
        remaining = amount
        for row in loan.schedule.filter(paid=False).order_by('seq'):
            due = row.principal_due + row.interest_due
            if remaining >= due:
                row.paid = True
                row.paid_date = to_date(pay_date or loan.disbursement_date)
                row.journal_entry = txn.journal_entry
                row.save(update_fields=['paid', 'paid_date', 'journal_entry'])
                remaining -= due
            else:
                break
        if loan.outstanding_principal <= 0 and (loan.accrued_interest or Decimal("0")) <= 0:
            loan.status = LoanStatus.CLOSED
        loan.save(update_fields=['accrued_interest', 'outstanding_principal', 'status'])
        return loan

    @transaction.atomic
    def set_floating_rate(self, loan, new_rate, employee=None):
        if loan.rate_type != 'FLOATING':
            raise ValidationError("Only FLOATING-rate loans can be re-rated.")
        loan.rate = Decimal(str(new_rate))
        loan.save(update_fields=['rate'])
        self._generate_schedule(loan)  # re-amortise unpaid installments
        return loan
