"""
Shared machinery for the four payroll posting services.

Three things all of them need, and which are easy to get subtly wrong if each service
rolls its own: the idempotency key lookup, line accumulation with correct grouping, and a
balance assertion that fails with a message someone can act on.

Not in the plan's original file list — extracted once the second service repeated the
first. The services themselves stay thin: read config, build lines, post.
"""

from collections import OrderedDict
from decimal import Decimal

from django.core.exceptions import ValidationError

from accounting.models import JournalEntry
from accounting.payroll_accounting.utils.config_resolver import quantize_amount


ZERO = Decimal('0.00')


# =============================================================================
# IDEMPOTENCY
# =============================================================================

# JournalEntry.external_id is globally unique, which is what makes it the idempotency key.
# HRM retries a failed post — a network timeout after ERP committed is the case that
# matters — and must not produce a second voucher for the same payroll run.

SOURCE_PAYROLL_ACCRUAL = 'PAYROLL_ACCRUAL'
SOURCE_PAYROLL_DISB = 'PAYROLL_DISB'
SOURCE_EMP_LOAN_DISB = 'EMP_LOAN_DISB'
SOURCE_EMP_ADV_DISB = 'EMP_ADV_DISB'


def build_external_id(source, *parts):
    """``SOURCE:part:part`` — the voucher's idempotency key. Max 120 chars in the column."""
    key = ':'.join([source] + [str(p) for p in parts if p not in (None, '')])
    if len(key) > 120:
        raise ValidationError(f"Idempotency key is too long for the column: {key!r}")
    return key


def find_existing_entry(external_id):
    """
    The voucher already posted under this key, if any.

    Deliberately does not filter on status: a REVERSED entry still occupies the key, and
    returning it tells the caller "this was posted and then reversed" rather than letting a
    re-post fail on the unique constraint. ``posting_reversal_service`` releases the key
    when a corrected re-post is intended.
    """
    return (
        JournalEntry.objects
        .select_related('journal', 'company', 'currency')
        .filter(external_id=external_id)
        .first()
    )


# =============================================================================
# LINE ACCUMULATION
# =============================================================================

class LineAccumulator:
    """
    Collects journal lines, merging those that are genuinely the same line.

    Grouping key is ``(account, cost_center, subsidiary_entity, side)``. That is what makes
    a 400-employee run produce a readable voucher: the expense side collapses to a handful
    of lines per cost center, while the employee-tagged control legs stay one per employee
    because their subsidiary differs.

    Insertion order is preserved (debits added first stay first), so the voucher reads the
    way an accountant would write it.
    """

    def __init__(self):
        self._lines = OrderedDict()

    def add(self, *, account, cost_center, amount, side, description,
            subsidiary_entity=None, merge=True):
        """
        Add one leg. ``amount`` is quantised and zero amounts are dropped.

        ``merge=False`` forces a distinct line even when the key matches — used where a
        per-employee breakdown must survive even if two employees somehow share a
        subsidiary entity.
        """
        amount = quantize_amount(amount)
        if amount == ZERO:
            return
        if amount < ZERO:
            raise ValidationError(
                f"Negative amount {amount} for '{description}'. Payroll postings carry the "
                "sign in the debit/credit side, never in the amount."
            )
        if account is None:
            raise ValidationError(f"No GL account resolved for '{description}'.")
        if cost_center is None:
            raise ValidationError(f"No cost center resolved for '{description}'.")

        key = (
            str(getattr(account, 'pk', account)),
            str(getattr(cost_center, 'pk', cost_center)),
            str(getattr(subsidiary_entity, 'pk', '')) if subsidiary_entity else '',
            side,
            len(self._lines) if not merge else '',
        )
        existing = self._lines.get(key)
        if existing:
            existing[side] += amount
            return

        self._lines[key] = {
            'account': account,
            'cost_center': cost_center,
            'subsidiary_entity': subsidiary_entity,
            'description': description,
            'debit': amount if side == 'debit' else ZERO,
            'credit': amount if side == 'credit' else ZERO,
        }

    def debit(self, **kwargs):
        self.add(side='debit', **kwargs)

    def credit(self, **kwargs):
        self.add(side='credit', **kwargs)

    def totals(self):
        debit = sum((ln['debit'] for ln in self._lines.values()), ZERO)
        credit = sum((ln['credit'] for ln in self._lines.values()), ZERO)
        return quantize_amount(debit), quantize_amount(credit)

    def as_lines(self):
        """
        Debits first, then credits, each in the order they were added.

        Services build lines employee by employee, which would otherwise interleave the two
        sides. A voucher reads the way it is written down — every debit, then every credit.
        """
        lines = list(self._lines.values())
        return (
            [ln for ln in lines if ln['debit'] > ZERO]
            + [ln for ln in lines if ln['debit'] == ZERO]
        )

    def __len__(self):
        return len(self._lines)


# =============================================================================
# VALIDATION
# =============================================================================

def assert_balanced(accumulator, context):
    """
    Refuse an unbalanced voucher before it reaches PostingEngine.

    PostingEngine checks this too, but its message names only the two totals. By the time
    it fires, the entry row and all its lines already exist and have to be rolled back. A
    payload arithmetic error is HRM's bug, and the message should say so with the numbers.
    """
    debit, credit = accumulator.totals()
    if debit != credit:
        raise ValidationError(
            f"{context} does not balance: debit {debit} vs credit {credit} "
            f"(difference {quantize_amount(debit - credit)}). "
            "The payroll figures sent by HRM are internally inconsistent; no voucher was created."
        )
    if debit == ZERO:
        raise ValidationError(
            f"{context} has no amounts to post. Every line came to zero."
        )
    return debit


def post_employee_control_disbursement(
    *, company, payload, source, control_account_field, control_purpose,
    document_label, id_field,
):
    """
    Post a two-line "money out to one employee against an employee control account" voucher.

        Dr  <control account>  [EMP]   disbursed amount
            Cr  Bank / Cash ledger

    Loans and advances differ only in which control account is debited and what the voucher
    is called, so both services delegate here rather than each carrying its own copy of the
    resolve-check-post sequence. Recovery of either is a credit inside the monthly accrual,
    not a voucher of its own.

    Returns ``(JournalEntry, amount)``.
    """
    from accounting.bank_management.utils.posting_common import post_entry_lines, to_date

    from accounting.payroll_accounting.utils.config_resolver import (
        build_cost_center_map,
        get_base_currency,
        get_payroll_config,
        require_account,
        resolve_bank_ledger,
        resolve_cash_ledger,
        resolve_cost_center_for_employee,
        resolve_disbursement_journal,
    )
    from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
        get_employee_subsidiary,
        get_employees_by_id,
    )

    disbursement_id = payload.get(id_field)
    if not disbursement_id:
        raise ValidationError(f"{id_field} is required to post a {document_label.lower()}.")

    employee_id = str(payload.get('employee_id') or '')
    if not employee_id:
        raise ValidationError(f"employee_id is required to post a {document_label.lower()}.")

    external_id = build_external_id(source, disbursement_id)
    existing = find_existing_entry(external_id)
    if existing:
        return existing, entry_debit_total(existing)

    amount = quantize_amount(payload.get('amount'))
    if amount <= ZERO:
        article = 'An' if document_label[:1].upper() in 'AEIOU' else 'A'
        raise ValidationError(
            f"{article} {document_label.lower()} must be for a positive amount (got {amount})."
        )

    config = get_payroll_config(company)
    journal = resolve_disbursement_journal(config)
    currency = get_base_currency(company)
    disbursement_date = to_date(payload.get('disbursement_date'))
    if not disbursement_date:
        raise ValidationError(
            f"disbursement_date is required to post a {document_label.lower()}."
        )

    control_account = require_account(config, control_account_field, control_purpose)

    employee = get_employees_by_id(company, [employee_id])[employee_id]
    subsidiary = get_employee_subsidiary(company, employee)
    cost_center_map = build_cost_center_map(
        company, config, {getattr(employee, 'working_location_id', None)},
    )
    cost_center = resolve_cost_center_for_employee(employee, cost_center_map, config)
    who = f"{employee_id} {getattr(employee, 'employee_full_name', '')}".strip()

    method = str(payload.get('payment_method') or 'BANK').upper()
    if method == 'CASH':
        payment_account = resolve_cash_ledger(company, config)
        source_label = 'cash'
    else:
        payment_account, bank_account = resolve_bank_ledger(
            company, config, payload.get('erp_bank_account_id'),
        )
        source_label = f"{bank_account.bank.name} {bank_account.account_number}"

    lines = LineAccumulator()
    lines.debit(
        account=control_account, cost_center=cost_center, amount=amount,
        subsidiary_entity=subsidiary,
        description=f"{document_label} — {who}",
    )
    lines.credit(
        account=payment_account, cost_center=cost_center, amount=amount,
        description=f"{document_label} paid from {source_label} — {who}",
    )

    total = assert_balanced(lines, f"{document_label} for {who}")

    entry = post_entry_lines(
        company=company,
        journal=journal,
        date=disbursement_date,
        currency=currency,
        narration=f"{document_label} — {who}",
        reference=payload.get('reference') or str(disbursement_id),
        lines=lines.as_lines(),
        external_id=external_id,
        external_object_display=f"HRM {document_label} {disbursement_id}",
        is_system_generated=True,
        system_source=source,
    )
    return entry, total


def entry_debit_total(entry):
    """Debit total of a posted entry — the amount, for the idempotent-return path."""
    from django.db.models import Sum
    from django.db.models.functions import Coalesce

    total = entry.lines.aggregate(debit=Coalesce(Sum('debit'), Decimal('0')))['debit']
    return quantize_amount(total)


def assert_employee_balanced(employee_id, debit_total, credit_total):
    """
    Per-employee balance check, run before the voucher-wide one.

    A 400-employee run that is out by 0.02 is nearly impossible to diagnose from the
    voucher totals alone. Checking each employee's own gross-vs-(net + deductions) first
    means the error names the one employee whose figures are wrong.
    """
    debit_total = quantize_amount(debit_total)
    credit_total = quantize_amount(credit_total)
    if debit_total != credit_total:
        raise ValidationError(
            f"Payroll figures for employee {employee_id} do not balance: gross components "
            f"{debit_total} but net pay plus deductions {credit_total} "
            f"(difference {quantize_amount(debit_total - credit_total)}). "
            "Check that gross = basic + allowances + overtime + bonus and "
            "net = gross - all deductions for this employee."
        )
