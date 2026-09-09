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

**A batch may mix methods and accounts.** Employees are grouped by what actually pays them —
method plus the specific bank or cash account — and each group credits its own ledger line.
That grouping is the whole point: head office paid by transfer out of one account and a site
paid in cash out of its own float are two different assets leaving the business, and a
voucher that merged them would reconcile against neither.

**The instruments are real.** A BANK group also produces a ``BankTransaction`` so the bank
book and the reconciliation see the payment; a CHEQUE group produces actual ``Cheque`` rows
on actual leaves. See ``payment_mechanism`` — including why they are all created unposted.
"""

from collections import OrderedDict
from decimal import Decimal

from django.core.exceptions import ValidationError

from accounting.bank_management.utils.posting_common import post_entry_lines, to_date

from accounting.payroll_accounting.utils.config_resolver import (
    build_cost_center_map,
    get_base_currency,
    get_payroll_config,
    payroll_location_ref,
    quantize_amount,
    require_account,
    resolve_cost_center_for_employee,
    resolve_disbursement_journal,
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
              'erp_cost_center_id': uuid|None,  # consolidated only, see _cheque_cost_center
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
    journal = resolve_disbursement_journal(config)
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
            # Cr the funding account. Merges per (account, cost center), so a location's
            # slice of the withdrawal stays visible without one line per person.
            lines.credit(
                account=funding.ledger_account,
                cost_center=member['cost_center'],
                amount=member['amount'],
                description=disbursement_funding_line(
                    method=funding.method,
                    bank_account=funding.bank_account,
                    cash_account=funding.cash_account,
                    headcount=len(group['members']),
                    location=member['location'],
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

def _group_by_funding(employee_rows, payload, company, config, employees, subsidiaries,
                      cost_center_map, location_names):
    """
    ``{funding_key: {'funding': FundingSource, 'members': [...]}}``, insertion-ordered.

    The key is method plus the account named for it, so two employees paid by transfer out
    of different bank accounts land in different groups and get different credit lines —
    which is the only way each account's balance can be right.

    Each funding source is resolved once per group rather than once per employee: the
    lookups are database round trips, and a 400-person run drawing on one account should
    make one of them.
    """
    batch_bank = payload.get('erp_bank_account_id')
    batch_cash = payload.get('erp_cash_account_id')

    groups = OrderedDict()

    for row in employee_rows:
        employee_id = str(row['employee_id'])
        amount = quantize_amount(row.get('net_salary'))
        if amount == ZERO:
            # Nothing to pay and nothing to say about it. A zero line would fail the
            # accumulator's own guard anyway.
            continue

        employee = employees[employee_id]
        method = normalise_method(row.get('payment_method'))

        # Per-employee override first, then the batch default, then the company's.
        bank_id = row.get('erp_bank_account_id') or batch_bank
        cash_id = row.get('erp_cash_account_id') or batch_cash

        key = (method, str(bank_id or ''), str(cash_id or ''))
        group = groups.get(key)
        if group is None:
            group = groups[key] = {
                'funding': resolve_funding(
                    company, config, method,
                    erp_bank_account_id=bank_id, erp_cash_account_id=cash_id,
                ),
                'members': [],
                'total': ZERO,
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


def _dominant_group(groups):
    """The group paying out the most, which is what the voucher narration should lead with."""
    return max(groups.values(), key=lambda g: g['total'])


# =============================================================================
# INSTRUMENTS
# =============================================================================

def _create_instruments(*, company, config, journal, entry, groups, payment_date, currency,
                        run_label, batch_seq, salary_payable, payload):
    """
    The bank transactions and cheques behind the voucher that was just written.

    Runs after the entry exists because both need to point at it. Anything that fails here
    fails the whole disbursement — the caller holds the transaction — which is deliberate:
    a voucher claiming a cheque was written, with no cheque, is worse than a refusal.
    """
    cheque_config = payload.get('cheque') or {}

    for group in groups.values():
        funding = group['funding']

        if funding.method == CASH:
            # Cash leaves no instrument and has no statement to reconcile against.
            continue

        if funding.method == CHEQUE:
            _write_cheques(
                company=company, journal=journal, entry=entry, group=group,
                cheque_config=cheque_config, payment_date=payment_date,
                salary_payable=salary_payable, run_label=run_label, config=config,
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
            cost_center=group['members'][0]['cost_center'],
            counterparty_account=salary_payable,
        )


def _write_cheques(*, company, journal, entry, group, cheque_config, payment_date,
                   salary_payable, run_label, config):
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

    if mode == CHEQUE_CONSOLIDATED:
        cost_center = _cheque_cost_center(group, cheque_config, config)
        issue_cheque(
            amount=group['total'],
            cost_center=cost_center,
            payee_name=cheque_config.get('payee_name') or '',
            remarks=f"Salary — {run_label}, {len(group['members'])} employees",
            **common,
        )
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
            **common,
        )


def _cheque_cost_center(group, cheque_config, config):
    """
    Which cost center a single cheque covering several people is booked against.

    A consolidated cheque spans everyone in the group, who may sit under different cost
    centers, so there is no derivable answer — the caller names one. Falling back to the
    first member's is not arbitrary in the common case: a consolidated cheque is normally
    written for one location's staff, and then every member shares that cost center anyway.
    """
    named = cheque_config.get('erp_cost_center_id')
    if named:
        from cost_center.models import CostCenter
        cost_center = CostCenter.objects.filter(pk=named, is_active=True).first()
        if not cost_center:
            raise ValidationError(
                f"Cost center {named} was not found, so the consolidated cheque has nowhere "
                "to be booked."
            )
        return cost_center
    return group['members'][0]['cost_center']


def _entry_total(entry):
    from django.db.models import Sum
    from django.db.models.functions import Coalesce

    total = entry.lines.aggregate(debit=Coalesce(Sum('debit'), Decimal('0')))['debit']
    return quantize_amount(total)
