"""
Post an EMPLOYEE LOAN DISBURSEMENT voucher.

    Dr  Employee Loan Receivable  [EMP]   disbursed amount
        Cr  Bank / Cash ledger

Recognises the loan as an asset — the company is owed this money — tagged to the employee
so ``Σ subsidiary balances == the control account balance`` at all times. Repayment is a
credit to the same account inside the monthly payroll accrual, which is why there is no
separate recovery voucher.

Called from ``sync_consumer/hrm_payroll_views.py`` when HRM disburses an approved loan.
The call is synchronous and blocking on the HRM side: if this fails, HRM does not record
the disbursement, because a loan marked disbursed with no voucher is money that left the
business with no accounting record.

No ``@transaction.atomic`` — the caller owns the transaction.
"""

from accounting.payroll_accounting.utils.posting_support import (
    SOURCE_EMP_LOAN_DISB,
    post_employee_control_disbursement,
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
