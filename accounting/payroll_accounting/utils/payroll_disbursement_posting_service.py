"""
Post the salary DISBURSEMENT voucher.

Fires when HRM marks a payroll run (or part of one) as paid. Settles the liability the
ACCRUAL created and takes the money out of the bank:

    Dr  Salary Payable  [EMP, per paid employee]   net pay
        Cr  Bank ledger  (BankAccount.tagged_ledger_account)   Σ BANK-method employees
        Cr  Cash ledger  (config.default_cash_account)         Σ CASH-method employees

Partial runs are supported: each ``mark_as_paid`` call carries its own ``batch_seq`` and
produces its own voucher, so paying 300 employees today and 100 tomorrow gives two vouchers
that between them clear the accrual exactly.

Splitting the credit by payment method matters because cash and bank are different assets —
one is reconciled against a statement and the other against a cash count.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError

from accounting.bank_management.utils.posting_common import post_entry_lines, to_date

from accounting.payroll_accounting.utils.config_resolver import (
    build_cost_center_map,
    get_base_currency,
    get_payroll_config,
    quantize_amount,
    require_account,
    resolve_bank_ledger,
    resolve_cash_ledger,
    resolve_cost_center_for_employee,
    resolve_disbursement_journal,
    validate_cost_center_coverage,
)
from accounting.payroll_accounting.utils.employee_subsidiary_resolver import (
    get_employee_subsidiaries,
    get_employees_by_id,
)
from accounting.payroll_accounting.utils.posting_support import (
    SOURCE_PAYROLL_DISB,
    ZERO,
    LineAccumulator,
    assert_balanced,
    build_external_id,
    find_existing_entry,
)

# Anything that is not explicitly cash settles through the bank. CHEQUE included: a cheque
# is drawn on a bank account and credits the same GL account — whether it has cleared is a
# bank-reconciliation question, not a payroll one.
CASH_METHODS = {'CASH'}


def post_payroll_disbursement(*, company, payload):
    """
    Post (or return the already-posted) disbursement voucher for one payment batch.

    ``payload``:

        {
          'payroll_run_id':      str,           # HRM PayrollRun pk
          'batch_seq':           int|str,       # 1 for the first mark_as_paid call, 2 for the next
          'run_label':           str,
          'payment_date':        'YYYY-MM-DD',
          'reference':           str,           # optional
          'erp_bank_account_id': uuid|None,     # None ⇒ config.default_payroll_bank_account
          'employees': [{
              'employee_id':    str,
              'net_salary':     Decimal-ish,
              'payment_method': 'BANK' | 'CASH' | 'CHEQUE',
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
        {getattr(e, 'working_location_id', None) for e in employees.values()},
        employees=employees.values(),
    )
    validate_cost_center_coverage(cost_center_map, employees.values())

    run_label = payload.get('run_label') or f"Payroll run {run_id}"
    narration = f"Salary disbursement — {run_label}"

    # Resolve the payment sources only if the batch actually uses them, so a company that
    # never pays cash is not forced to configure a cash account.
    methods = {str(row.get('payment_method') or 'BANK').upper() for row in employee_rows}
    bank_ledger = None
    cash_ledger = None
    if methods - CASH_METHODS:
        bank_ledger, bank_account = resolve_bank_ledger(
            company, config, payload.get('erp_bank_account_id'),
        )
        narration = (
            f"{narration} (via {bank_account.bank.name} "
            f"{bank_account.account_number})"
        )
    if methods & CASH_METHODS:
        cash_ledger = resolve_cash_ledger(company, config)

    lines = LineAccumulator()

    for row in employee_rows:
        employee_id = str(row['employee_id'])
        employee = employees[employee_id]
        net_salary = quantize_amount(row.get('net_salary'))
        if net_salary == ZERO:
            continue

        cost_center = resolve_cost_center_for_employee(employee, cost_center_map, config)
        who = f"{employee_id} {getattr(employee, 'employee_full_name', '')}".strip()
        method = str(row.get('payment_method') or 'BANK').upper()

        lines.debit(
            account=salary_payable, cost_center=cost_center, amount=net_salary,
            subsidiary_entity=subsidiaries[employee_id],
            description=f"Net salary paid — {who}",
        )
        lines.credit(
            account=cash_ledger if method in CASH_METHODS else bank_ledger,
            cost_center=cost_center, amount=net_salary,
            description=(
                f"Salary paid in cash — {run_label}" if method in CASH_METHODS
                else f"Salary paid from bank — {run_label}"
            ),
        )

    total = assert_balanced(lines, f"Salary disbursement for {run_label}")

    entry = post_entry_lines(
        company=company,
        journal=journal,
        date=payment_date,
        currency=currency,
        narration=narration,
        reference=payload.get('reference') or run_label,
        lines=lines.as_lines(),
        external_id=external_id,
        external_object_display=f"HRM Payroll Run {run_id} payment batch {batch_seq}",
        is_system_generated=True,
        system_source=SOURCE_PAYROLL_DISB,
    )
    return entry, total


def _entry_total(entry):
    from django.db.models import Sum
    from django.db.models.functions import Coalesce

    total = entry.lines.aggregate(debit=Coalesce(Sum('debit'), Decimal('0')))['debit']
    return quantize_amount(total)
