"""
Post an EMPLOYEE SALARY ADVANCE DISBURSEMENT voucher.

    Dr  Employee Advance  [EMP]   disbursed amount
        Cr  Bank / Cash ledger

Same shape as a loan disbursement and for the same reason — an advance is salary paid
early, so until payroll recovers it the company holds a receivable against that employee.
It uses a separate control account from loans so the two can be aged and reported apart:
an advance is recovered from the next run, a loan over many.

Recovery is a credit inside the monthly payroll accrual, not a voucher of its own.

No ``@transaction.atomic`` — the caller owns the transaction.
"""

from accounting.payroll_accounting.utils.posting_support import (
    SOURCE_EMP_ADV_DISB,
    SOURCE_EMP_ADV_OPENING,
    post_employee_control_disbursement,
    post_employee_control_disbursement_batch,
    post_employee_control_opening,
    post_employee_control_opening_batch,
)


def post_employee_advance_disbursement(*, company, payload):
    """
    Post (or return the already-posted) voucher for one advance disbursement.

    ``payload``:

        {
          'advance_disbursement_id': str,        # HRM AdvanceDisbursement pk — idempotency key
          'employee_id':             str,
          'amount':                  Decimal-ish,
          'disbursement_date':       'YYYY-MM-DD',
          'payment_method':          'BANK' | 'CASH' | 'CHEQUE',
          'erp_bank_account_id':     uuid|None,
          'reference':               str,        # optional
        }

    Returns ``(JournalEntry, amount)``.
    """
    return post_employee_control_disbursement(
        company=company,
        payload=payload,
        source=SOURCE_EMP_ADV_DISB,
        control_account_field='employee_advance',
        control_purpose='employee salary advance',
        document_label='Salary advance disbursement',
        id_field='advance_disbursement_id',
    )


def post_employee_advance_opening_balance(*, company, payload):
    """
    Bring one legacy advance's unrecovered balance onto the ledger.

        Dr  Employee Advance  [EMP]   unrecovered balance
            Cr  Opening balance / suspense

    Advances carry a second legacy shape as well as the pre-integration one: HRM's
    ``SalaryAdvance.PAID_STATUSES`` counts ``PAID`` alongside ``DISBURSED``, and a ``PAID``
    row has no ``AdvanceDisbursement`` behind it at all, so no receivable was ever raised for
    it however recently it was entered. Both are the same problem and take the same voucher.

    ``payload``:

        {
          'advance_id':  str,           # HRM SalaryAdvance pk — the idempotency key
          'employee_id': str,
          'amount':      Decimal-ish,   # still to recover, not the original advance
          'as_of_date':  'YYYY-MM-DD',
          'reference':   str,           # optional
        }

    Returns ``(JournalEntry, amount)``.
    """
    return post_employee_control_opening(
        company=company,
        payload=payload,
        source=SOURCE_EMP_ADV_OPENING,
        control_account_field='employee_advance',
        control_purpose='employee salary advance',
        document_label='Salary advance opening balance',
        id_field='advance_id',
    )


def post_employee_advance_opening_balance_batch(*, company, payload):
    """
    Bring a whole batch of legacy advances onto the ledger in one voucher.

    Same shape as the loan batch, keyed on ``advance_id``. Covers both advances disbursed
    before the integration and HRM's legacy ``PAID`` status, which counts as disbursed but
    has no ``AdvanceDisbursement`` row behind it.

    Returns ``(JournalEntry|None, total, results)``.
    """
    return post_employee_control_opening_batch(
        company=company,
        payload=payload,
        source=SOURCE_EMP_ADV_OPENING,
        control_account_field='employee_advance',
        control_purpose='employee salary advance',
        document_label='Salary advance opening balance',
        id_field='advance_id',
    )


def post_employee_advance_disbursement_batch(*, company, payload):
    """
    Pay out many approved salary advances on one voucher. Keyed on
    ``advance_disbursement_id``; otherwise identical to the loan batch.

    Returns ``(JournalEntry|None, total, results)``.
    """
    return post_employee_control_disbursement_batch(
        company=company,
        payload=payload,
        source=SOURCE_EMP_ADV_DISB,
        control_account_field='employee_advance',
        control_purpose='employee salary advance',
        document_label='Salary advance disbursement',
        id_field='advance_disbursement_id',
    )
