"""
Post the monthly salary ACCRUAL voucher.

Fires when HRM's payroll run reaches APPROVED. Recognises the payroll expense and the
liability to each employee — no money has moved yet; that is the DISBURSEMENT voucher.

    Dr  Basic Salary Expense          [CC]                 Σ base salary
    Dr  Allowance Expense (per type)  [CC]                 Σ allowances
    Dr  Overtime Expense              [CC]                 Σ overtime
    Dr  Bonus Expense                 [CC]                 Σ bonus
        Cr  Salary Payable              [EMP, per employee] net pay
        Cr  Tax Payable                 [EMP, per employee] tax withheld
        Cr  Mess Fooding Payable        [CC]               Σ meals withheld
        Cr  Deductions Payable (per type)                  Σ other deductions
        Cr  Employee Loan Receivable    [EMP, per employee] loan principal recovered
        Cr  Loan Interest Income        [CC]               Σ loan interest recovered
        Cr  Employee Advance            [EMP, per employee] advance recovered

It balances because ``net = gross − Σ deductions`` and gross is decomposed across the debit
side. Loan and advance recovery are deductions from net pay that settle a receivable rather
than creating a liability, which is why they credit an asset account.

Every line carries the employee's cost center, so each cost center's slice of the voucher
balances on its own — grouped lines group by (account, cost center), not by account alone.

**Which lines carry an employee and which do not is a deliberate distinction**, because
``LineAccumulator`` keys on (account, cost center, subsidiary, side): a line with a
subsidiary stays one per employee, and a line without one merges across everyone in the cost
centre. The four employee-tagged credits are the balances that belong to a *person* — what
they are owed, what they owe, and the tax withheld against their name — and each has to be
answerable for one employee. Everything else is the company's own expense or income and
belongs to a *place*, so it merges and its description names no one.

No ``@transaction.atomic`` here: the caller owns the transaction, matching every other
posting service in the codebase (see ``GRNJournalPostingService``).
"""

import logging
from decimal import Decimal

from django.core.exceptions import ValidationError

from accounting.bank_management.utils.posting_common import post_entry_lines, to_date

from accounting.payroll_accounting.models import (
    MESS_FOODING_REF_ID,
    PayrollComponentKind,
)
from accounting.payroll_accounting.utils.config_resolver import (
    build_component_account_map,
    build_cost_center_map,
    get_base_currency,
    get_payroll_config,
    payroll_location_ref,
    pin_payroll_locations,
    quantize_amount,
    require_account,
    resolve_component_account,
    resolve_cost_center_for_employee,
    resolve_payroll_journal,
    validate_cost_center_coverage,
)
from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
    get_employee_subsidiaries,
    get_employees_by_id,
)
from accounting.payroll_accounting.utils.payment_mechanism import (
    record_document_links,
    record_source_link,
)
from accounting.payroll_accounting.utils.voucher_approval import route_for_approval

logger = logging.getLogger(__name__)
from accounting.payroll_accounting.utils.narration_builder import (
    accrual_employee_line,
    accrual_expense_line,
    accrual_narration,
    location_of,
    who_is,
)
from accounting.payroll_accounting.utils.posting_support import (
    SOURCE_PAYROLL_ACCRUAL,
    ZERO,
    LineAccumulator,
    assert_balanced,
    assert_employee_balanced,
    build_external_id,
    find_existing_entry,
)


def _amount(value):
    return quantize_amount(value)


#: Suffix on the description of a line that collects a deduction an *earlier* payroll could
#: not cover. Same account and dimensions as this month's amount, but posted as its own line
#: so the ledger shows what this run recovered for earlier months.
CARRIED_SUFFIX = ' (carried from earlier period)'


def _carried_part(row, field, total, employee_label):
    """The part of ``row[field]`` that collects an earlier period's arrear.

    Optional on the wire: an HRM that does not send it gets exactly the old single line.
    Never negative and never more than the total it is part of — anything else is a payload
    defect, refused rather than posted.
    """
    carried = _amount(row.get(f'{field}_carried'))
    if carried < ZERO or carried > total:
        raise ValidationError(
            f"{employee_label}: carried {field.replace('_', ' ')} {carried} is outside "
            f"0..{total}, the total it is part of."
        )
    return carried


def _credit_current_and_carried(lines, *, total, carried, account, cost_center,
                                subsidiary, what, who, location):
    """Credit ``total`` split into this month's part and the carried part."""
    current = total - carried
    if current:
        lines.credit(
            account=account, cost_center=cost_center, amount=current,
            subsidiary_entity=subsidiary,
            description=accrual_employee_line(what=what, who=who, location=location),
        )
    if carried:
        lines.credit(
            account=account, cost_center=cost_center, amount=carried,
            subsidiary_entity=subsidiary, merge=False,
            description=accrual_employee_line(
                what=f'{what}{CARRIED_SUFFIX}', who=who, location=location),
        )


def post_payroll_accrual(*, company, payload):
    """
    Post (or return the already-posted) accrual voucher for one payroll run.

    ``payload`` — see ``sync_consumer/hrm_payroll_views.py`` for the wire format:

        {
          'payroll_run_id': str,          # HRM PayrollRun pk — the idempotency key
          'run_label':      str,          # e.g. 'July 2026 Payroll', used in the narration
          'accrual_date':   'YYYY-MM-DD', # normally the pay period end date
          'period_start':   'YYYY-MM-DD', # optional, for the narration only
          'period_end':     'YYYY-MM-DD', # optional, for the narration only
          'reference':      str,          # optional, HRM's own run reference
          'employees': [{
              'employee_id':      str,
              'base_salary':      Decimal-ish,
              'overtime':         Decimal-ish,
              'bonus':            Decimal-ish,
              'allowances':       [{'component_ref_id', 'label', 'amount'}],
              'net_salary':       Decimal-ish,
              'tax':              Decimal-ish,
              'deductions':       [{'component_ref_id', 'label', 'amount'}],
              'loan_principal':   Decimal-ish,
              'loan_interest':    Decimal-ish,
              'advance_recovery': Decimal-ish,
              # Optional: the part of each figure above that collects an arrear an
              # earlier payroll carried forward. Same account, posted as its own line.
              'tax_carried':            Decimal-ish,
              'loan_principal_carried': Decimal-ish,
              'advance_recovery_carried': Decimal-ish,
              # and on a deduction component: 'carried': true
          }, ...]
        }

    Returns ``(JournalEntry, total_amount)``.
    """
    run_id = payload.get('payroll_run_id')
    if not run_id:
        raise ValidationError("payroll_run_id is required to post a payroll accrual.")

    employee_rows = payload.get('employees') or []
    if not employee_rows:
        raise ValidationError(
            f"Payroll run {run_id} carries no employee records, so there is nothing to accrue."
        )

    external_id = build_external_id(SOURCE_PAYROLL_ACCRUAL, run_id)
    existing = find_existing_entry(external_id)
    if existing:
        # Already posted. Returning it rather than raising is what makes an HRM retry safe.
        return existing, _entry_total(existing)

    config = get_payroll_config(company)
    journal = resolve_payroll_journal(config)
    currency = get_base_currency(company)
    accrual_date = to_date(payload.get('accrual_date'))
    if not accrual_date:
        raise ValidationError("accrual_date is required to post a payroll accrual.")

    # ── Resolve every employee, subsidiary and cost center up front ──────────
    # Three queries for the whole run rather than three per employee.
    employee_ids = [str(row.get('employee_id') or '') for row in employee_rows]
    blank = [i for i, e in enumerate(employee_ids) if not e]
    if blank:
        raise ValidationError(
            f"{len(blank)} employee record(s) in payroll run {run_id} have no employee_id."
        )

    employees = get_employees_by_id(company, employee_ids)
    pin_payroll_locations(employees, employee_rows)
    subsidiaries = get_employee_subsidiaries(company, list(employees.values()))
    # Employee locations, plus every mess fooding location referenced by a deduction. The
    # mess is usually a site the run already pays from, but it need not be — someone can be
    # fed by a mess whose own site has nobody on this run — and a location missing from the
    # map resolves to None, which would silently drop that credit back onto the eater's
    # cost centre.
    location_refs = {payroll_location_ref(e) for e in employees.values()}
    for row in employee_rows:
        for deduction in row.get('deductions') or []:
            mess_ref = deduction.get('cost_center_location_ref')
            if mess_ref:
                location_refs.add(str(mess_ref))

    cost_center_map = build_cost_center_map(
        company, config, location_refs, employees=employees.values(),
    )
    # Fail the whole run before building any line, naming every employee who still needs a
    # cost center rather than one per retry.
    validate_cost_center_coverage(cost_center_map, employees.values())
    component_accounts = build_component_account_map(company)

    lines = LineAccumulator()
    run_label = payload.get('run_label') or f"Payroll run {run_id}"

    # Names for the descriptions, taken from the cost center resolution that already ran.
    # Display only — the amounts and the dimensions they post to were all settled above.
    location_names = cost_center_map.location_names
    locations_seen = set()
    # One per employee, for HRMVoucherDocumentLink. Collected in the same pass that builds
    # the lines so the two cannot drift apart.
    payroll_documents = []

    context = AccrualContext(
        config=config, cost_center_map=cost_center_map, location_names=location_names,
        component_accounts=component_accounts, run_id=run_id, run_label=run_label,
    )
    for row in employee_rows:
        employee_id = str(row['employee_id'])
        employee = employees[employee_id]
        subsidiary = subsidiaries[employee_id]
        cost_center = resolve_cost_center_for_employee(employee, cost_center_map, config)
        who = who_is(employee, employee_id)
        location = location_of(employee, location_names, cost_center)
        locations_seen.add(location)

        payroll_documents.append({
            # The payslip where HRM sends one, the employee otherwise: an older HRM that
            # does not send the record id still gets a usable link rather than none.
            'hrm_object_id': row.get('payroll_record_id') or f"{run_id}:{employee_id}",
            # A payslip has no page of its own; the run does.
            'hrm_parent_id': run_id,
            'employee_id': employee_id,
            'amount': _amount(row.get('net_salary')),
            'label': f"Payslip — {who}",
        })

        gross_side, net_side = add_employee_accrual_lines(
            lines, row, context=context, cost_center=cost_center, subsidiary=subsidiary,
            who=who, location=location,
        )
        assert_employee_balanced(who or employee_id, gross_side, net_side)

    total = assert_balanced(lines, f"Payroll accrual for {run_label}")

    narration = accrual_narration(
        run_label=run_label,
        period_start=payload.get('period_start'),
        period_end=payload.get('period_end') or payload.get('accrual_date'),
        headcount=len(employee_rows),
        location_count=len(locations_seen),
        gross=total,
    )

    entry = post_entry_lines(
        company=company,
        journal=journal,
        date=accrual_date,
        currency=currency,
        narration=narration,
        reference=payload.get('reference') or run_label,
        lines=lines.as_lines(),
        external_id=external_id,
        external_object_display=(
            f"HRM Payroll Run {run_id} — {run_label} "
            f"({len(employee_rows)} employees, {len(locations_seen)} location(s))"
        ),
        is_system_generated=True,
        system_source=SOURCE_PAYROLL_ACCRUAL,
        # Left SUBMITTED. Finance posts payroll deliberately after reading it — see
        # posting_common's module docstring.
        finalize=False,
    )

    record_source_link(
        entry=entry, company=company, source_type=SOURCE_PAYROLL_ACCRUAL,
        hrm_object_id=run_id, label=run_label,
    )
    # The payslips this voucher accrues, one link each. The source link above names the run;
    # this names what is inside it, so a reader who wants to know why a particular employee
    # appears on the voucher has something to open. Every link routes to the run, because
    # that is the page HRM actually has.
    record_document_links(
        entry=entry, company=company, source_type=SOURCE_PAYROLL_ACCRUAL,
        documents=payroll_documents,
    )
    entry._payroll_approval = route_for_approval(
        entry, company,
        submitted_by_employee_id=payload.get('submitted_by_employee_id'),
        submitted_by_name=payload.get('submitted_by_name') or '',
    )
    return entry, total


class AccrualContext:
    """What every employee row of one accrual needs, resolved once for the whole run."""

    def __init__(self, *, config, cost_center_map, location_names, component_accounts,
                 run_id, run_label):
        self.config = config
        self.cost_center_map = cost_center_map
        self.location_names = location_names
        self.component_accounts = component_accounts
        self.run_id = run_id
        self.run_label = run_label


def add_employee_accrual_lines(lines, row, *, context, cost_center, subsidiary, who, location):
    """Add one employee's slice of the accrual to ``lines``; return ``(debits, credits)``.

    The one definition of what an employee's accrual looks like. ``post_payroll_accrual``
    calls it for every row, and the cost-centre reclass calls it twice for one row — on the
    old cost centre and the new — so a reclass moves exactly the lines the accrual posted.
    """
    config = context.config
    cost_center_map = context.cost_center_map
    location_names = context.location_names
    component_accounts = context.component_accounts
    run_id = context.run_id
    run_label = context.run_label
    employee_id = str(row['employee_id'])

    gross_side = ZERO
    net_side = ZERO

    # ── Debits: what the employee earned ────────────────────────────────
    base_salary = _amount(row.get('base_salary'))
    if base_salary:
        lines.debit(
            account=require_account(config, 'basic_salary_expense', 'basic salary expense'),
            cost_center=cost_center, amount=base_salary,
            description=accrual_expense_line(
                component='Basic salary', location=location, run_label=run_label),
        )
        gross_side += base_salary

    overtime = _amount(row.get('overtime'))
    if overtime:
        lines.debit(
            account=require_account(config, 'overtime_expense', 'overtime expense'),
            cost_center=cost_center, amount=overtime,
            description=accrual_expense_line(
                component='Overtime', location=location, run_label=run_label),
        )
        gross_side += overtime

    bonus = _amount(row.get('bonus'))
    if bonus:
        lines.debit(
            account=require_account(config, 'bonus_expense', 'bonus expense'),
            cost_center=cost_center, amount=bonus,
            description=accrual_expense_line(
                component='Bonus', location=location, run_label=run_label),
        )
        gross_side += bonus

    for allowance in row.get('allowances') or []:
        amount = _amount(allowance.get('amount'))
        if not amount:
            continue
        label = allowance.get('label') or 'Allowance'
        account = resolve_component_account(
            component_accounts, PayrollComponentKind.ALLOWANCE,
            allowance.get('component_ref_id'), config.allowance_expense_default, label,
        )
        lines.debit(
            account=account, cost_center=cost_center, amount=amount,
            description=accrual_expense_line(
                component=label, location=location, run_label=run_label),
        )
        gross_side += amount

    # ── Credits: where the gross went ───────────────────────────────────
    net_salary = _amount(row.get('net_salary'))
    if net_salary:
        lines.credit(
            account=require_account(config, 'salary_payable', 'salary payable'),
            cost_center=cost_center, amount=net_salary, subsidiary_entity=subsidiary,
            description=accrual_employee_line(
                what='Net salary payable', who=who, location=location),
        )
        net_side += net_salary

    # Tax withheld is employee-tagged, like the other three balances that belong to a
    # person rather than to a place.
    #
    # It used to pass no subsidiary, and `LineAccumulator` keys on
    # (account, cost_center, subsidiary_entity, side) — so every employee's tax merged
    # into one credit line per cost centre, described by a sentence that named no
    # person. Withheld tax is money held on behalf of a named individual and remitted
    # against their TIN; "Head Office owes 412,000 of tax" cannot answer who it was
    # withheld from, and the sub-ledger statement that could had nothing in it.
    tax = _amount(row.get('tax'))
    if tax:
        _credit_current_and_carried(
            lines, total=tax,
            carried=_carried_part(row, 'tax', tax, who or employee_id),
            account=require_account(config, 'tax_payable', 'payroll tax withheld'),
            cost_center=cost_center, subsidiary=subsidiary,
            what='Income tax withheld', who=who, location=location,
        )
        net_side += tax

    for deduction in row.get('deductions') or []:
        amount = _amount(deduction.get('amount'))
        if not amount:
            continue
        label = deduction.get('label') or 'Deduction'
        ref_id = deduction.get('component_ref_id')

        # Mess fooding gets its own account, and stays merged per cost centre.
        #
        # It arrives with a sentinel ref id rather than a DeductionType id because it is
        # not built from a DeductionType at all — see MESS_FOODING_REF_ID on the HRM
        # side. Without the sentinel it was indistinguishable from any other regular
        # deduction and posted to the catch-all, so what the canteen had collected could
        # not be read off the ledger.
        #
        # Only the *fallback* changes: an explicit PayrollComponentAccountMap row still
        # wins, and a company that has not configured a mess fooding account still falls
        # through to the catch-all rather than failing to post.
        fallback = config.other_deductions_payable_default
        if ref_id == MESS_FOODING_REF_ID:
            fallback = config.mess_fooding_payable or fallback

        account = resolve_component_account(
            component_accounts, PayrollComponentKind.DEDUCTION, ref_id,
            fallback, label,
        )

        # Mess fooding credits the cost centre of the *mess*, not of the employee.
        #
        # The company advances the mess's money against the site that runs it, and this
        # credit is what clears that advance — so it has to come back to the same site
        # or the advance never nets to zero there. People do eat at a mess that is not
        # their own site, so the two differ often enough to matter. Only this line
        # moves: the salary expense stays on the employee's own cost centre, because
        # that cost does belong to the project employing them.
        #
        # HRM sends the mess's location per component. An unrecognised location falls
        # back to the employee's cost centre rather than failing the run — a credit on a
        # less precise cost centre still leaves the ledger correct in total.
        line_cost_center = cost_center
        line_location = location
        mess_location_ref = deduction.get('cost_center_location_ref')
        if mess_location_ref:
            mess_cost_center = cost_center_map.get(str(mess_location_ref))
            if mess_cost_center:
                line_cost_center = mess_cost_center
                line_location = location_names.get(
                    str(mess_location_ref)) or line_location
            else:
                logger.warning(
                    "Payroll run %s: no cost center for mess fooding location %s; "
                    "crediting the employee's own cost center instead.",
                    run_id, mess_location_ref,
                )

        carried = bool(deduction.get('carried'))
        lines.credit(
            account=account, cost_center=line_cost_center, amount=amount,
            # An arrear collected from an earlier period posts as its own line, so the
            # ledger shows what this run recovered for months gone by.
            merge=not carried,
            description=accrual_expense_line(
                component=f"{label} withheld{CARRIED_SUFFIX if carried else ''}",
                location=line_location, run_label=run_label),
        )
        net_side += amount

    # Loan and advance recovery settle a receivable rather than creating a liability,
    # so they credit the employee-tagged asset accounts the disbursement debited.
    loan_principal = _amount(row.get('loan_principal'))
    if loan_principal:
        _credit_current_and_carried(
            lines, total=loan_principal,
            carried=_carried_part(row, 'loan_principal', loan_principal, who or employee_id),
            account=require_account(
                config, 'employee_loan_receivable', 'employee loan receivable'),
            cost_center=cost_center, subsidiary=subsidiary,
            what='Loan principal recovered', who=who, location=location,
        )
        net_side += loan_principal

    # Interest is the company's income, not a balance owed to or by the employee, so it
    # stays merged per cost centre like the other income and expense lines. Its
    # description has to match that: it used to use `accrual_employee_line`, which names
    # a person — and on a line that merges across every employee sharing a cost centre,
    # the surviving name is whichever employee happened to be processed first. A
    # merged figure gets a description that names no one; see narration_builder.
    loan_interest = _amount(row.get('loan_interest'))
    if loan_interest:
        lines.credit(
            account=require_account(config, 'loan_interest_income', 'employee loan interest'),
            cost_center=cost_center, amount=loan_interest,
            description=accrual_expense_line(
                component='Loan interest earned', location=location, run_label=run_label),
        )
        net_side += loan_interest

    advance_recovery = _amount(row.get('advance_recovery'))
    if advance_recovery:
        # A carried advance clears the same employee-tagged receivable as this month's
        # installment: it is the same debt, collected late.
        _credit_current_and_carried(
            lines, total=advance_recovery,
            carried=_carried_part(row, 'advance_recovery', advance_recovery,
                                  who or employee_id),
            account=require_account(config, 'employee_advance', 'employee salary advance'),
            cost_center=cost_center, subsidiary=subsidiary,
            what='Salary advance recovered', who=who, location=location,
        )
        net_side += advance_recovery


    return gross_side, net_side


def _entry_total(entry):
    """Debit total of an already-posted entry, for the idempotent-return path."""
    from django.db.models import Sum
    from django.db.models.functions import Coalesce

    total = entry.lines.aggregate(
        debit=Coalesce(Sum('debit'), Decimal('0')),
    )['debit']
    return quantize_amount(total)
