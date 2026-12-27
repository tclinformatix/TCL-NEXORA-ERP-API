"""
Post an EMPLOYEE LOAN DISBURSEMENT voucher.

    Dr  Employee Loan Receivable  [EMP]   disbursed amount
        Cr  Bank / Cash ledger

Recognises the loan as an asset — the company is owed this money — tagged to the employee
so ``Σ subsidiary balances == the control account balance`` at all times. Repayment through
payroll is a credit to the same account inside the monthly accrual, so it has no voucher of
its own; money the employee pays in directly does (``post_employee_loan_settlement``).

Called from ``sync_consumer/hrm_payroll_views.py`` when HRM disburses an approved loan.
The call is synchronous and blocking on the HRM side: if this fails, HRM does not record
the disbursement, because a loan marked disbursed with no voucher is money that left the
business with no accounting record.

No ``@transaction.atomic`` — the caller owns the transaction.
"""

from accounting.payroll_accounting.utils.posting_support import (
    SOURCE_EMP_LOAN_DISB,
    SOURCE_EMP_LOAN_OPENING,
    SOURCE_EMP_LOAN_SETTLE,
    post_employee_control_disbursement,
    post_employee_control_disbursement_batch,
    post_employee_control_opening,
    post_employee_control_opening_batch,
    post_employee_control_receipt,
)


def post_employee_loan_disbursement(*, company, payload):
    """
    Post (or return the already-posted) voucher for one loan disbursement.

    ``payload``:

        {
          'loan_disbursement_id': str,        # HRM LoanDisbursement pk — the idempotency key
          'employee_id':          str,
          'amount':               Decimal-ish,
          'disbursement_date':    'YYYY-MM-DD',
          'payment_method':       'BANK' | 'CASH' | 'CHEQUE',
          'erp_bank_account_id':  uuid|None,  # None ⇒ config.default_payroll_bank_account
          'reference':            str,        # optional, e.g. the cheque number
        }

    Returns ``(JournalEntry, amount)``.
    """
    return post_employee_control_disbursement(
        company=company,
        payload=payload,
        source=SOURCE_EMP_LOAN_DISB,
        control_account_field='employee_loan_receivable',
        control_purpose='employee loan receivable',
        document_label='Employee loan disbursement',
        id_field='loan_disbursement_id',
    )


def post_employee_loan_settlement(*, company, payload):
    """
    Post (or return the already-posted) voucher for one payment an employee made against a
    loan outside payroll.

    ``payload``: ``loan_settlement_receipt_id`` (the idempotency key), ``employee_id``,
    ``principal_amount``, ``interest_amount``, ``receipt_date``, ``payment_method`` and the
    optional account, cheque and reference fields described on
    ``posting_support.post_employee_control_receipt``.

    Returns ``(JournalEntry, amount)``.
    """
    return post_employee_control_receipt(
        company=company,
        payload=payload,
        source=SOURCE_EMP_LOAN_SETTLE,
        control_account_field='employee_loan_receivable',
        control_purpose='employee loan receivable',
        interest_account_field='loan_interest_income',
        interest_purpose='employee loan interest',
        document_label='Employee loan settlement',
        id_field='loan_settlement_receipt_id',
    )


def post_employee_loan_opening_balance(*, company, payload):
    """
    Bring one legacy loan's outstanding principal onto the ledger.

        Dr  Employee Loan Receivable  [EMP]   outstanding principal
            Cr  Opening balance / suspense

    For loans paid out before this module existed, where no disbursement voucher was ever
    written. Without it payroll's monthly recovery credits a receivable that was never
    debited. See ``posting_support.post_employee_control_opening``.

    ``payload``:

        {
          'loan_id':      str,           # HRM EmployeeLoan pk — the idempotency key
          'employee_id':  str,
          'amount':       Decimal-ish,   # outstanding principal, not the original loan
          'as_of_date':   'YYYY-MM-DD',
          'reference':    str,           # optional
        }

    Returns ``(JournalEntry, amount)``.
    """
    return post_employee_control_opening(
        company=company,
        payload=payload,
        source=SOURCE_EMP_LOAN_OPENING,
        control_account_field='employee_loan_receivable',
        control_purpose='employee loan receivable',
        document_label='Employee loan opening balance',
        id_field='loan_id',
    )


def post_employee_loan_opening_balance_batch(*, company, payload):
    """
    Bring a whole batch of legacy loans onto the ledger in one voucher.

    The batch counterpart of ``post_employee_loan_opening_balance`` above, which stays for
    the single-loan endpoint. One employee-tagged debit line per loan, one merged contra
    credit per cost center — see ``posting_support.post_employee_control_opening_batch`` for
    why consolidating costs the employee sub-ledger nothing.

    ``payload``: ``{'as_of_date', 'batch_id'?, 'reference'?, 'items': [{'loan_id',
    'employee_id', 'amount', 'reference'?}, ...]}``.

    Returns ``(JournalEntry|None, total, results)``.
    """
    return post_employee_control_opening_batch(
        company=company,
        payload=payload,
        source=SOURCE_EMP_LOAN_OPENING,
        control_account_field='employee_loan_receivable',
        control_purpose='employee loan receivable',
        document_label='Employee loan opening balance',
        id_field='loan_id',
    )


def post_employee_loan_disbursement_batch(*, company, payload):
    """
    Pay out many approved loans on one voucher.

    The batch counterpart of ``post_employee_loan_disbursement`` above, which stays for the
    one-at-a-time path — a single payment somebody makes deliberately still deserves a
    voucher of its own. This is for paying out an approved batch, where a voucher each would
    mean hundreds of them for one act of paying people.

    Employees are grouped by what actually pays them, so a batch mixing bank and cash credits
    each account correctly; cheque items still get a cheque each, because a cheque is made
    out to a person.

    Returns ``(JournalEntry|None, total, results)``.
    """
    return post_employee_control_disbursement_batch(
        company=company,
        payload=payload,
        source=SOURCE_EMP_LOAN_DISB,
        control_account_field='employee_loan_receivable',
        control_purpose='employee loan receivable',
        document_label='Employee loan disbursement',
        id_field='loan_disbursement_id',
    )
