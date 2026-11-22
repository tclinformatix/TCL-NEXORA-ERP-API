"""
Post the salary DISBURSEMENT voucher.

Fires when HRM disburses a payroll run, or part of one. Settles the liability the ACCRUAL
created and takes the money out of wherever it actually came from:

    Dr  Salary Payable  [EMP, per paid employee]   net pay
        Cr  Bank ledger  (BankAccount.tagged_ledger_account)   Σ BANK  employees
        Cr  Bank ledger  (the drawn-on account)                Σ CHEQUE employees
        Cr  Cash ledger  (the named cash-on-hand account)      Σ CASH  employees

Partial runs are supported: each disbursement carries its own ``batch_seq`` and produces its
own voucher, so paying 300 employees today and 100 tomorrow gives two vouchers that between
them clear the accrual exactly.

A voucher uses one payment method and its configured journal. HRM splits a mixed salary
batch into one voucher per method before calling this service. Within that method, employees
are grouped by the bank or cash account that pays them so each source credits its own line.

**The instruments are real.** A BANK group also produces a ``BankTransaction`` so the bank
book and the reconciliation see the payment; a CHEQUE group produces actual ``Cheque`` rows
on actual leaves. See ``payment_mechanism`` — including why they are all created unposted.
"""

from collections import OrderedDict
from decimal import Decimal

from django.core.exceptions import ValidationError

from accounting.bank_management.utils.config_resolver import get_default_cost_center
from accounting.bank_management.utils.posting_common import post_entry_lines, to_date

from accounting.payroll_accounting.utils.config_resolver import (
    build_cost_center_map,
    get_base_currency,
    get_payroll_config,
    payroll_location_ref,
    pin_payroll_locations,
    quantize_amount,
    require_account,
    resolve_cost_center_for_employee,
    resolve_salary_payment_journal,
    validate_cost_center_coverage,
)
from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
    get_employee_subsidiaries,
    get_employees_by_id,
)
from accounting.payroll_accounting.utils.narration_builder import (
    disbursement_employee_line,
    disbursement_funding_line,
    disbursement_narration,
    location_of,
    method_summary,
    who_is,
)
from accounting.payroll_accounting.utils.payment_mechanism import (
    CASH,
    CHEQUE,
    cheque_book_bank_account_id,
    create_bank_transaction,
    issue_cheque,
    normalise_method,
    record_document_links,
    record_source_link,
    resolve_funding,
)
from accounting.payroll_accounting.utils.voucher_approval import route_for_approval
from accounting.payroll_accounting.utils.posting_support import (
    SOURCE_PAYROLL_DISB,
    ZERO,
    LineAccumulator,
    assert_balanced,
    build_external_id,
    find_existing_entry,
)

#: One consolidated cheque for the whole group, or one per employee. Both are legitimate:
#: a salary transfer to the bank is usually a single cheque, while genuinely cheque-paid
#: staff each need their own.
CHEQUE_CONSOLIDATED = 'CONSOLIDATED'
CHEQUE_PER_EMPLOYEE = 'PER_EMPLOYEE'


def post_payroll_disbursement(*, company, payload):
    """
    Post (or return the already-posted) disbursement voucher for one payment batch.

    ``payload``:

        {
          'payroll_run_id':      str,           # HRM PayrollRun pk
          'batch_seq':           str,           # content-hashed by HRM; part of the key
          'run_label':           str,
          'payment_date':        'YYYY-MM-DD',
          'reference':           str,           # optional
          'bank_advice_ref':     str,           # optional, for the narration
          'erp_bank_account_id': uuid|None,     # batch default; None ⇒ company default
          'erp_cash_account_id': uuid|None,     # batch default; None ⇒ company default
          'cheque': {                           # only read when a CHEQUE employee exists
              'mode':          'CONSOLIDATED' | 'PER_EMPLOYEE',
              'cheque_book_id': uuid,
              'cheque_date':   'YYYY-MM-DD',    # defaults to payment_date
              'payee_name':    str,             # consolidated only; per-employee uses names
              'is_post_dated': bool,
              'erp_cost_center_id': uuid|None,  # ignored - a consolidated cheque is allocated over its payees' cost centres
              'cheque_leaf_id': int|None,       # consolidated: the page to write it on
              'leaf_assignments': {employee_id: int},  # per-employee: each one's page
          },
          'employees': [{
              'employee_id':    str,
              'net_salary':     Decimal-ish,
              'payment_method': 'BANK' | 'CASH' | 'CHEQUE',
              'erp_bank_account_id': uuid|None,   # per-employee override
              'erp_cash_account_id': uuid|None,   # per-employee override
          }, ...]
        }

    Returns ``(JournalEntry, total_amount)``.
    """
    run_id = payload.get('payroll_run_id')
    if not run_id:
        raise ValidationError("payroll_run_id is required to post a payroll disbursement.")

    batch_seq = payload.get('batch_seq')
    if batch_seq in (None, ''):
        raise ValidationError(
            "batch_seq is required to post a payroll disbursement. It distinguishes one "
            "payment batch from the next within the same run, and is what keeps a retry "
            "from creating a second voucher."
        )

    employee_rows = payload.get('employees') or []
    if not employee_rows:
        raise ValidationError(
            f"Payment batch {batch_seq} of payroll run {run_id} names no employees, "
            "so there is nothing to disburse."
        )

    external_id = build_external_id(SOURCE_PAYROLL_DISB, run_id, batch_seq)
    existing = find_existing_entry(external_id)
    if existing:
        return existing, _entry_total(existing)

    config = get_payroll_config(company)
    payment_methods = {
        normalise_method(row.get('payment_method')) for row in employee_rows
    }
    if len(payment_methods) != 1:
        raise ValidationError(
            'A salary payment voucher must contain one payment method. '
            'Send separate batches for bank, cash and cheque payments.'
        )
    journal = resolve_salary_payment_journal(config, payment_methods.pop())
    currency = get_base_currency(company)
    payment_date = to_date(payload.get('payment_date'))
    if not payment_date:
        raise ValidationError("payment_date is required to post a payroll disbursement.")

    salary_payable = require_account(config, 'salary_payable', 'salary payable')

    employee_ids = [str(row.get('employee_id') or '') for row in employee_rows]
    if not all(employee_ids):
        raise ValidationError(
            f"Some employee records in payment batch {batch_seq} have no employee_id."
        )

    employees = get_employees_by_id(company, employee_ids)
    pin_payroll_locations(employees, employee_rows)
    subsidiaries = get_employee_subsidiaries(company, list(employees.values()))
    cost_center_map = build_cost_center_map(
        company, config,
        {payroll_location_ref(e) for e in employees.values()},
        employees=employees.values(),
    )
    validate_cost_center_coverage(cost_center_map, employees.values())

    run_label = payload.get('run_label') or f"Payroll run {run_id}"
    location_names = cost_center_map.location_names

    # ── Group employees by what actually pays them ───────────────────────────
    groups = _group_by_funding(
        employee_rows, payload, company, config, employees, subsidiaries,
        cost_center_map, location_names,
    )

    # The bank or cash leg is credited per cost centre too: one line for each cost centre
    # the group's employees sit under, carrying their share. The payable debits clear the
    # accrual cost centre by cost centre, so this keeps every cost centre balanced on its own
    # - a batch that pays several locations from one account (one cheque, one transfer) no
    # longer parks the whole withdrawal on one cost centre. It is what the loan and advance
    # disbursements already do. The company default is only for an instrument that spans
    # cost centres and can carry one (a bank transaction, a cheque's header).
    funding_cost_center = get_default_cost_center(company)

    lines = LineAccumulator()

    for group in groups.values():
        funding = group['funding']

        for member in group['members']:
            # Dr the payable, employee by employee. These never merge — the subsidiary
            # differs — which is what lets one person's payable be traced end to end.
            lines.debit(
                account=salary_payable,
                cost_center=member['cost_center'],
                amount=member['amount'],
                subsidiary_entity=member['subsidiary'],
                description=disbursement_employee_line(
                    who=member['who'], location=member['location'], method=funding.method,
                ),
            )

        # Cr the funding account, once per cost centre in the group. Not merged across
        # groups: a cheque group and a transfer group drawing on the same ledger account
        # stay apart, so each still reconciles against its own instrument.
        for share in members_by_cost_center(group['members']):
            lines.credit(
                account=funding.ledger_account,
                cost_center=share['cost_center'],
                amount=share['amount'],
                merge=False,
                description=disbursement_funding_line(
                    method=funding.method,
                    bank_account=funding.bank_account,
                    cash_account=funding.cash_account,
                    headcount=share['headcount'],
                ),
            )

    total = assert_balanced(lines, f"Salary disbursement for {run_label}")

    dominant = _dominant_group(groups)
    narration = disbursement_narration(
        run_label=run_label,
        batch_seq=batch_seq,
        method_summary=method_summary(
            dominant['funding'].method,
            bank_account=dominant['funding'].bank_account,
            cash_account=dominant['funding'].cash_account,
        ) + (f" and {len(groups) - 1} other source(s)" if len(groups) > 1 else ''),
        headcount=sum(len(g['members']) for g in groups.values()),
        total=total,
        advice_ref=payload.get('bank_advice_ref'),
    )

    entry = post_entry_lines(
        company=company,
        journal=journal,
        date=payment_date,
        currency=currency,
        narration=narration,
        reference=payload.get('reference') or run_label,
        lines=lines.as_lines(),
        external_id=external_id,
        external_object_display=(
            f"HRM Payroll Run {run_id} payment batch {batch_seq} — {run_label}"
        ),
        is_system_generated=True,
        system_source=SOURCE_PAYROLL_DISB,
        # Left SUBMITTED for finance to post; the instruments below are created unposted
        # to match. See posting_common and payment_mechanism.
        finalize=False,
    )

    record_source_link(
        entry=entry, company=company, source_type=SOURCE_PAYROLL_DISB,
        # Keyed on the batch, but a reader wants the run — that is the page that exists.
        hrm_object_id=f"{run_id}:{batch_seq}", hrm_parent_id=run_id,
        label=f"{run_label} — batch {batch_seq}",
    )
    # The payslips this batch settles, one link each. The source link above names the
    # batch; this names who is in it.
    record_document_links(
        entry=entry, company=company, source_type=SOURCE_PAYROLL_DISB,
        documents=[
            {
                'hrm_object_id': (
                    member['payroll_record_id']
                    or f"{run_id}:{batch_seq}:{member['employee_id']}"
                ),
                'hrm_parent_id': run_id,
                'employee_id': member['employee_id'],
                'amount': member['amount'],
                'label': f"Salary payment — {member['who']}",
            }
            for group in groups.values()
            for member in group['members']
        ],
    )

    _create_instruments(
        company=company, config=config, journal=journal, entry=entry, groups=groups,
        payment_date=payment_date, currency=currency, run_label=run_label,
        batch_seq=batch_seq, salary_payable=salary_payable, payload=payload,
        funding_cost_center=funding_cost_center,
    )

    entry._payroll_approval = route_for_approval(
        entry, company,
        submitted_by_employee_id=payload.get('submitted_by_employee_id'),
        submitted_by_name=payload.get('submitted_by_name') or '',
    )
    return entry, total


# =============================================================================
# GROUPING
# =============================================================================

def _cheque_bank_account_id(company, cheque_config, named_bank_id, cache):
    """
    The bank account a group of cheques draws on: the chosen book's.

    A disburser picks the book, and the book belongs to exactly one account, so asking for
    the account as well only created a way for the two to disagree. A named account that is
    not the book's is refused. With no book at all the named account (or the company
    default) stands, and ``issue_cheque`` refuses the missing book in its own words.
    """
    book_id = (cheque_config or {}).get('cheque_book_id')
    if not book_id:
        return named_bank_id
    if book_id not in cache:
        cache[book_id] = cheque_book_bank_account_id(company, book_id)
    book_bank_id = str(cache[book_id])
    if named_bank_id and str(named_bank_id) != book_bank_id:
        raise ValidationError(
            f"Cheque book {book_id} belongs to a different bank account than the one named "
            f"for these cheques ({named_bank_id}). Pick a book of that account, or leave the "
            "account blank to draw on the book's own."
        )
    return book_bank_id


def _group_by_funding(employee_rows, payload, company, config, employees, subsidiaries,
                      cost_center_map, location_names):
    """
    ``{funding_key: {'funding': FundingSource, 'members': [...]}}``, insertion-ordered.

    The key is method plus the account named for it, so two employees paid by transfer out
    of different bank accounts land in different groups and get different credit lines —
    which is the only way each account's balance can be right.

    Cheque exceptions are keyed apart from the batch's cheques: they come off a different
    book, one cheque each, even when both books belong to the same account.

    Each funding source is resolved once per group rather than once per employee: the
    lookups are database round trips, and a 400-person run drawing on one account should
    make one of them.
    """
    batch_bank = payload.get('erp_bank_account_id')
    batch_cash = payload.get('erp_cash_account_id')

    groups = OrderedDict()
    book_accounts = {}

    for row in employee_rows:
        employee_id = str(row['employee_id'])
        amount = quantize_amount(row.get('net_salary'))
        if amount == ZERO:
            # Nothing to pay and nothing to say about it. A zero line would fail the
            # accumulator's own guard anyway.
            continue

        employee = employees[employee_id]
        method = normalise_method(row.get('payment_method'))
        # Only a cheque is written differently for an exception; a transfer or a cash payout
        # is the same instrument whoever asked for it.
        is_exception = bool(row.get('is_exception')) and method == CHEQUE

        # Per-employee override first, then the batch default, then the company's.
        bank_id = row.get('erp_bank_account_id') or batch_bank
        cash_id = row.get('erp_cash_account_id') or batch_cash

        if method == CHEQUE:
            # For an exception the batch's account belongs to the batch's transfers, not to
            # this cheque, so only an account named for the row itself can contradict the book.
            named = row.get('erp_bank_account_id') or (None if is_exception else batch_bank)
            bank_id = _cheque_bank_account_id(
                company, cheque_config_for(payload, is_exception), named, book_accounts,
            )

        key = (method, str(bank_id or ''), str(cash_id or ''), is_exception)
        group = groups.get(key)
        if group is None:
            group = groups[key] = {
                'funding': resolve_funding(
                    company, config, method,
                    erp_bank_account_id=bank_id, erp_cash_account_id=cash_id,
                ),
                'members': [],
                'total': ZERO,
                'is_exception': is_exception,
            }

        cost_center = resolve_cost_center_for_employee(employee, cost_center_map, config)
        group['members'].append({
            'employee_id': employee_id,
            # The payslip being settled, where HRM sends one. Carried through so the
            # voucher can name the documents it pays.
            'payroll_record_id': row.get('payroll_record_id') or '',
            'employee': employee,
            'subsidiary': subsidiaries[employee_id],
            'cost_center': cost_center,
            'amount': amount,
            'who': who_is(employee, employee_id),
            'location': location_of(employee, location_names, cost_center),
        })
        group['total'] += amount

    if not groups:
        raise ValidationError(
            "Every employee in this batch has a net salary of zero, so there is nothing "
            "to disburse."
        )
    return groups


def members_by_cost_center(members):
    """``[{cost_center, amount, headcount}]`` - a group's pay summed per cost centre, in the
    order the cost centres first appear."""
    shares = OrderedDict()
    for member in members:
        cost_center = member['cost_center']
        key = str(getattr(cost_center, 'pk', cost_center))
        share = shares.get(key)
        if share is None:
            share = shares[key] = {'cost_center': cost_center, 'amount': ZERO, 'headcount': 0}
        share['amount'] += member['amount']
        share['headcount'] += 1
    return list(shares.values())


def instrument_cost_center(group, fallback):
    """The one cost centre an instrument covering the whole group can carry: the members'
    own when they all share it, the company default when they span several."""
    shares = members_by_cost_center(group['members'])
    return shares[0]['cost_center'] if len(shares) == 1 else fallback


def _dominant_group(groups):
    """The group paying out the most, which is what the voucher narration should lead with."""
    return max(groups.values(), key=lambda g: g['total'])


# =============================================================================
# INSTRUMENTS
# =============================================================================

def _create_instruments(*, company, config, journal, entry, groups, payment_date, currency,
                        run_label, batch_seq, salary_payable, payload, funding_cost_center):
    """
    The bank transactions and cheques behind the voucher that was just written.

    Runs after the entry exists because both need to point at it. Anything that fails here
    fails the whole disbursement — the caller holds the transaction — which is deliberate:
    a voucher claiming a cheque was written, with no cheque, is worse than a refusal.

    A bank transaction is one movement of money for the whole group, so it carries the
    members' cost centre when they share one and the company default otherwise; the voucher's
    funding lines hold the per-cost-centre split.
    """
    for group in groups.values():
        funding = group['funding']

        if funding.method == CASH:
            # Cash leaves no instrument and has no statement to reconcile against.
            continue

        if funding.method == CHEQUE:
            _write_cheques(
                company=company, journal=journal, entry=entry, group=group,
                cheque_config=cheque_config_for(payload, group['is_exception']),
                payment_date=payment_date, salary_payable=salary_payable,
                run_label=run_label, config=config, funding_cost_center=funding_cost_center,
            )
            continue

        create_bank_transaction(
            company=company, funding=funding, entry=entry, amount=group['total'],
            txn_date=payment_date, currency=currency,
            narration=disbursement_funding_line(
                method=funding.method, bank_account=funding.bank_account,
                headcount=len(group['members']),
            ),
            reference=f"{run_label} batch {batch_seq}",
            cost_center=instrument_cost_center(group, funding_cost_center),
            counterparty_account=salary_payable,
        )


def cheque_config_for(payload, is_exception):
    """
    The cheque block a group of cheque payees is written from.

    Exceptions — employees an override moved onto cheque while the batch goes another way —
    come off the exception book, one cheque each, because each is a named person. Everyone
    else uses the batch's block. An exception with no block of its own falls back to the
    batch's, which is what an older caller that knows nothing of exceptions sends.
    """
    if is_exception and payload.get('exception_cheque'):
        return {**payload['exception_cheque'], 'mode': CHEQUE_PER_EMPLOYEE, 'payee_name': ''}
    return payload.get('cheque') or {}


def _write_cheques(*, company, journal, entry, group, cheque_config, payment_date,
                   salary_payable, run_label, config, funding_cost_center):
    """One cheque for the group, or one per employee, per the caller's choice."""
    mode = str(cheque_config.get('mode') or CHEQUE_CONSOLIDATED).upper()
    if mode not in (CHEQUE_CONSOLIDATED, CHEQUE_PER_EMPLOYEE):
        raise ValidationError(
            f"Unknown cheque mode {mode!r}. Choose {CHEQUE_CONSOLIDATED} for a single "
            f"cheque covering the batch, or {CHEQUE_PER_EMPLOYEE} for one each."
        )

    cheque_date = to_date(cheque_config.get('cheque_date')) or payment_date
    book_id = cheque_config.get('cheque_book_id')
    is_post_dated = bool(cheque_config.get('is_post_dated'))

    common = dict(
        company=company, funding=group['funding'], entry=entry, journal=journal,
        control_account=salary_payable, cheque_book_id=book_id, cheque_date=cheque_date,
        is_post_dated=is_post_dated,
    )

    # Pages chosen in HRM's disburse window. Anyone not named — and a caller that names
    # nobody — gets the book's next free page, exactly as before.
    assignments = {str(key): value for key, value
                   in (cheque_config.get('leaf_assignments') or {}).items() if value}
    chosen = [str(value) for value in assignments.values()]
    if len(chosen) != len(set(chosen)):
        raise ValidationError(
            "The same cheque page was chosen for more than one employee. Each cheque needs "
            "a page of its own.")

    if mode == CHEQUE_CONSOLIDATED:
        cost_center = instrument_cost_center(group, funding_cost_center)
        cheque = issue_cheque(
            cheque_leaf_id=cheque_config.get('cheque_leaf_id') or None,
            amount=group['total'],
            cost_center=cost_center,
            # A cheque must name a project, and the company's default dimension often has
            # none; the payees' own cost centre is the next truest answer.
            project=(
                getattr(cost_center, 'cost_center_project', None)
                or getattr(group['members'][0]['cost_center'], 'cost_center_project', None)
            ),
            payee_name=cheque_config.get('payee_name') or '',
            remarks=f"Salary — {run_label}, {len(group['members'])} employees",
            **common,
        )
        _allocate_cheque(cheque, group)
        return

    for member in group['members']:
        issue_cheque(
            amount=member['amount'],
            cost_center=member['cost_center'],
            subsidiary_entity=member['subsidiary'],
            payee_name=(
                getattr(member['employee'], 'employee_full_name', '') or member['employee_id']
            ),
            remarks=f"Salary — {run_label}",
            cheque_leaf_id=assignments.get(str(member['employee_id'])),
            **common,
        )


def _allocate_cheque(cheque, group):
    """Write how a consolidated cheque splits over its payees' cost centres.

    The cost centre a caller used to name for the cheque (``erp_cost_center_id``) is no longer
    read: one cheque spanning several locations has no single right answer, and the split is
    derivable from who it pays.
    """
    from accounting.cheque_management.models import ChequeCostAllocation

    ChequeCostAllocation.objects.bulk_create([
        ChequeCostAllocation(
            cheque=cheque, cost_center=share['cost_center'],
            project=getattr(share['cost_center'], 'cost_center_project', None),
            amount=share['amount'], headcount=share['headcount'],
        )
        for share in members_by_cost_center(group['members'])
    ])


def _entry_total(entry):
    from django.db.models import Sum
    from django.db.models.functions import Coalesce

    total = entry.lines.aggregate(debit=Coalesce(Sum('debit'), Decimal('0')))['debit']
    return quantize_amount(total)
