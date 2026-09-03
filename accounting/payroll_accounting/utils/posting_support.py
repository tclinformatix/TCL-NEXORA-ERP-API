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

# Legacy debt brought onto the ledger. Keyed on the loan or advance itself rather than on a
# disbursement: a legacy row's outstanding balance is a property of the parent, and several
# legacy disbursements against one loan are one opening balance, not several.
SOURCE_EMP_LOAN_OPENING = 'EMP_LOAN_OPENING'
SOURCE_EMP_ADV_OPENING = 'EMP_ADV_OPENING'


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
    Post a two-line "money out to one employee against an employee control account" voucher,
    and create whatever instrument the payment method actually implies.

        Dr  <control account>  [EMP]   disbursed amount
            Cr  Bank / Cash ledger

    Loans and advances differ only in which control account is debited and what the voucher
    is called, so both services delegate here rather than each carrying its own copy of the
    resolve-check-post sequence. Recovery of either is a credit inside the monthly accrual,
    not a voucher of its own.

    **The method is carried out, not just recorded.** BANK produces a ``BankTransaction`` so
    the payment reaches the bank book and the reconciliation; CHEQUE writes a real cheque on
    a real leaf, printable, with its own lifecycle; CASH credits the named cash-on-hand
    account and produces no instrument, because there is none. Until this change CHEQUE was
    a word on the payload that quietly posted as a bank transfer and left nothing behind.

    ``payload`` (beyond the identifiers):

        {
          'amount', 'disbursement_date', 'reference',
          'payment_method':      'BANK' | 'CASH' | 'CHEQUE',
          'erp_bank_account_id': uuid|None,   # BANK / CHEQUE; None ⇒ company default
          'erp_cash_account_id': uuid|None,   # CASH;           None ⇒ company default
          'erp_cost_center_id':  uuid|None,   # override; else derived from the employee
          'erp_project_id':      uuid|None,   # cheques need a project; else from the cost center
          'cheque': {'cheque_book_id', 'cheque_number', 'cheque_date',
                     'payee_name', 'is_post_dated'},
        }

    Returns ``(JournalEntry, amount)``. The entry is left SUBMITTED — see ``posting_common``.
    """
    from accounting.bank_management.utils.posting_common import post_entry_lines, to_date

    from accounting.payroll_accounting.utils.config_resolver import (
        build_cost_center_map,
        get_base_currency,
        get_payroll_config,
        payroll_location_ref,
        require_account,
        resolve_cost_center_for_employee,
        resolve_disbursement_journal,
    )
    from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
        get_employee_subsidiary,
        get_employees_by_id,
    )
    from accounting.payroll_accounting.utils.narration_builder import (
        control_disbursement_narration,
        control_funding_line,
        control_receivable_line,
        who_is,
    )
    from accounting.payroll_accounting.utils.payment_mechanism import (
        CASH, CHEQUE, create_bank_transaction, issue_cheque, record_source_link,
        resolve_funding,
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
        company, config, {payroll_location_ref(employee)}, employees=[employee],
    )
    cost_center = _resolve_cost_center(
        payload.get('erp_cost_center_id'), employee, cost_center_map, config,
        resolve_cost_center_for_employee,
    )
    who = who_is(employee, employee_id)

    funding = resolve_funding(
        company, config, payload.get('payment_method'),
        erp_bank_account_id=payload.get('erp_bank_account_id'),
        erp_cash_account_id=payload.get('erp_cash_account_id'),
    )
    cheque_config = payload.get('cheque') or {}
    cheque_number = cheque_config.get('cheque_number')

    lines = LineAccumulator()
    lines.debit(
        account=control_account, cost_center=cost_center, amount=amount,
        subsidiary_entity=subsidiary,
        description=control_receivable_line(
            document_label=document_label, who=who, amount=amount),
    )
    lines.credit(
        account=funding.ledger_account, cost_center=cost_center, amount=amount,
        description=control_funding_line(
            method=funding.method, bank_account=funding.bank_account,
            cash_account=funding.cash_account, cheque_number=cheque_number, who=who,
        ),
    )

    total = assert_balanced(lines, f"{document_label} for {who}")

    entry = post_entry_lines(
        company=company,
        journal=journal,
        date=disbursement_date,
        currency=currency,
        narration=control_disbursement_narration(
            document_label=document_label, who=who, method=funding.method,
            bank_account=funding.bank_account, cash_account=funding.cash_account,
            cheque_number=cheque_number, reference=payload.get('reference'),
        ),
        reference=payload.get('reference') or str(disbursement_id),
        lines=lines.as_lines(),
        external_id=external_id,
        external_object_display=f"HRM {document_label} {disbursement_id} — {who}",
        is_system_generated=True,
        system_source=source,
        # Left SUBMITTED for finance to post; the instrument below is created unposted to
        # match. See posting_common and payment_mechanism.
        finalize=False,
    )

    record_source_link(
        entry=entry, company=company,
        source_type=source,
        hrm_object_id=disbursement_id,
        # The disbursement has no page of its own; the loan or advance does.
        hrm_parent_id=payload.get('hrm_parent_id') or '',
        label=f"{document_label} — {who}",
    )

    # ── The instrument the method actually implies ───────────────────────────
    cheque = None
    bank_txn = None

    if funding.method == CHEQUE:
        cheque = issue_cheque(
            company=company, funding=funding, entry=entry, journal=journal,
            amount=amount, cheque_date=to_date(cheque_config.get('cheque_date'))
            or disbursement_date,
            cost_center=cost_center, control_account=control_account,
            project=_resolve_project(payload.get('erp_project_id')),
            subsidiary_entity=subsidiary,
            cheque_book_id=cheque_config.get('cheque_book_id'),
            cheque_number=cheque_number,
            payee_name=(
                cheque_config.get('payee_name')
                or getattr(employee, 'employee_full_name', '') or employee_id
            ),
            is_post_dated=bool(cheque_config.get('is_post_dated')),
            remarks=f"{document_label} {disbursement_id}",
        )
    elif funding.method != CASH:
        bank_txn = create_bank_transaction(
            company=company, funding=funding, entry=entry, amount=amount,
            txn_date=disbursement_date, currency=currency,
            narration=control_funding_line(
                method=funding.method, bank_account=funding.bank_account, who=who),
            reference=payload.get('reference') or str(disbursement_id),
            cost_center=cost_center, counterparty_account=control_account,
            subsidiary_entity=subsidiary,
        )

    from accounting.payroll_accounting.utils.voucher_approval import route_for_approval

    # Handed back so HRM can store the ids and link to the instrument from its own screens.
    entry._payroll_cheque = cheque
    entry._payroll_bank_transaction = bank_txn
    entry._payroll_approval = route_for_approval(
        entry, company,
        submitted_by_employee_id=payload.get('submitted_by_employee_id'),
        submitted_by_name=payload.get('submitted_by_name') or '',
    )
    return entry, total


def post_employee_control_opening(
    *, company, payload, source, control_account_field, control_purpose,
    document_label, id_field,
):
    """
    Bring one legacy loan or advance onto the ledger.

        Dr  <control account>  [EMP]   outstanding legacy balance
            Cr  Opening balance / suspense

    **Why this voucher has to exist.** A loan disbursed before the integration was money that
    left the business with no journal entry, so the employee's control account has never been
    debited. Payroll then recovers it and credits that account every month, driving the
    receivable — and the employee's sub-ledger — steadily negative. The company appears to owe
    its staff money it is in fact collecting from them. Nothing else in the system can fix
    that: the recovery postings are correct, it is the opening position that is missing.

    **Why the credit is not bank or cash.** The cash went out in an earlier period and is
    already reflected in whatever opening trial balance was loaded. Crediting bank here would
    say it left twice. The contra is an equity or suspense account — the ordinary treatment
    for any balance carried in from a prior system — which is why
    ``employee_control_opening_balance`` refuses an asset account.

    ``payload``:

        {
          '<id_field>':        str,          # HRM loan / advance pk — the idempotency key
          'employee_id':       str,
          'amount':            Decimal-ish,  # outstanding, not originally disbursed
          'as_of_date':        'YYYY-MM-DD',
          'reference':         str,          # optional
          'erp_cost_center_id': uuid|None,   # optional override
        }

    Returns ``(JournalEntry, amount)``. Left SUBMITTED like every other payroll voucher —
    a backfill is a set of ordinary vouchers a human still has to approve, not a privileged
    write that bypasses the books.
    """
    from accounting.bank_management.utils.posting_common import post_entry_lines, to_date

    from accounting.payroll_accounting.utils.config_resolver import (
        build_cost_center_map,
        get_base_currency,
        get_payroll_config,
        payroll_location_ref,
        require_account,
        resolve_cost_center_for_employee,
        resolve_payroll_journal,
    )
    from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
        get_employee_subsidiary,
        get_employees_by_id,
    )
    from accounting.payroll_accounting.utils.narration_builder import (
        opening_balance_contra_line,
        opening_balance_control_line,
        opening_balance_narration,
        who_is,
    )
    from accounting.payroll_accounting.utils.payment_mechanism import record_source_link

    parent_id = payload.get(id_field)
    if not parent_id:
        raise ValidationError(f"{id_field} is required to post a {document_label.lower()}.")

    employee_id = str(payload.get('employee_id') or '')
    if not employee_id:
        raise ValidationError(f"employee_id is required to post a {document_label.lower()}.")

    external_id = build_external_id(source, parent_id)
    existing = find_existing_entry(external_id)
    if existing:
        return existing, entry_debit_total(existing)

    amount = quantize_amount(payload.get('amount'))
    if amount <= ZERO:
        raise ValidationError(
            f"A {document_label.lower()} must be for a positive amount (got {amount}). "
            "A legacy loan with nothing left outstanding needs no opening balance."
        )

    config = get_payroll_config(company)
    # The payroll journal, not the disbursement one: no money moves here. A disbursement
    # journal is usually a BANK/CASH journal, and a bank journal carrying an entry that never
    # touches the bank is exactly the kind of thing that makes a reconciliation unexplainable.
    journal = resolve_payroll_journal(config)
    currency = get_base_currency(company)

    as_of_date = to_date(payload.get('as_of_date'))
    if not as_of_date:
        raise ValidationError(
            f"as_of_date is required to post a {document_label.lower()} — it is the date the "
            "balance is being brought forward at."
        )

    control_account = require_account(config, control_account_field, control_purpose)
    contra_account = require_account(
        config, 'employee_control_opening_balance',
        'opening balance contra account for legacy employee debt',
    )

    employee = get_employees_by_id(company, [employee_id])[employee_id]
    subsidiary = get_employee_subsidiary(company, employee)
    cost_center_map = build_cost_center_map(
        company, config, {payroll_location_ref(employee)}, employees=[employee],
    )
    cost_center = _resolve_cost_center(
        payload.get('erp_cost_center_id'), employee, cost_center_map, config,
        resolve_cost_center_for_employee,
    )
    who = who_is(employee, employee_id)

    lines = LineAccumulator()
    lines.debit(
        account=control_account, cost_center=cost_center, amount=amount,
        subsidiary_entity=subsidiary,
        description=opening_balance_control_line(
            document_label=document_label, who=who, amount=amount),
    )
    lines.credit(
        account=contra_account, cost_center=cost_center, amount=amount,
        description=opening_balance_contra_line(who=who, as_of_date=as_of_date),
    )

    total = assert_balanced(lines, f"{document_label} for {who}")

    entry = post_entry_lines(
        company=company,
        journal=journal,
        date=as_of_date,
        currency=currency,
        narration=opening_balance_narration(
            document_label=document_label, who=who, as_of_date=as_of_date,
            reference=payload.get('reference'),
        ),
        reference=payload.get('reference') or str(parent_id),
        lines=lines.as_lines(),
        external_id=external_id,
        external_object_display=f"HRM {document_label} {parent_id} — {who}",
        is_system_generated=True,
        system_source=source,
        finalize=False,
    )

    record_source_link(
        entry=entry, company=company,
        source_type=source,
        hrm_object_id=parent_id,
        # The loan or advance is both the key and the page to open — unlike a disbursement,
        # which has a parent because it has no page of its own.
        hrm_parent_id=parent_id,
        label=f"{document_label} — {who}",
    )

    from accounting.payroll_accounting.utils.voucher_approval import route_for_approval

    entry._payroll_approval = route_for_approval(
        entry, company,
        submitted_by_employee_id=payload.get('submitted_by_employee_id'),
        submitted_by_name=payload.get('submitted_by_name') or '',
    )
    return entry, total


def _resolve_cost_center(named, employee, cost_center_map, config, fallback):
    """
    The cost center this disbursement is booked against.

    A caller may name one — a loan paid to someone on secondment belongs to the project
    bearing the cost, not to wherever their employee record still points. Otherwise it is
    derived from the employee exactly as everything else in payroll is.
    """
    if named:
        from cost_center.models import CostCenter
        cost_center = CostCenter.objects.filter(pk=named, is_active=True).first()
        if not cost_center:
            raise ValidationError(
                f"Cost center {named} was not found or is inactive."
            )
        return cost_center
    return fallback(employee, cost_center_map, config)


def _resolve_project(named):
    """An explicitly named project for a cheque, or None to derive it from the cost center."""
    if not named:
        return None
    from project_management.models import Project
    project = Project.objects.filter(pk=named).first()
    if not project:
        raise ValidationError(f"Project {named} was not found.")
    return project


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
