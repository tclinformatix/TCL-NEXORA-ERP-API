from django.urls import path
from .views import WebhookBatchReceiverView, WebhookReceiverView
from .company_views import CompanyLookupView
from .hrm_signatory_views import (
    HRMSignatoryCreateApprovalsView,
    HRMSignatoryApproveView,
    HRMSignatoryRejectView,
    HRMSignatoryOverrideApproveView,
    HRMSignatoryOverrideRejectView,
    HRMSignatoryDetailsView,
    HRMSignatoryHistoryView,
    HRMSignatoryCanActView,
    HRMSignatoryDeleteApprovalsView,
    HRMSignatoryFinalSignatoriesView,
    HRMSignatoryImportApprovalsView,
    HRMSignatoryResetApprovalsView,
    HRMSignatoryCheckExistingLayersView,
    HRMSignatoryEmployeeTasksView,
    HRMSignatoryBulkView,
)
from .hrm_payroll_views import (
    HRMPayrollPostAccrualView,
    HRMPayrollPostCostCenterReclassView,
    HRMPayrollPostDisbursementView,
    HRMPayrollPostLoanDisbursementBatchView,
    HRMPayrollPostLoanDisbursementView,
    HRMPayrollPostLoanSettlementView,
    HRMPayrollPostAdvanceDisbursementBatchView,
    HRMPayrollPostAdvanceDisbursementView,
    HRMPayrollPostLoanOpeningBalanceBatchView,
    HRMPayrollPostLoanOpeningBalanceView,
    HRMPayrollPostAdvanceOpeningBalanceBatchView,
    HRMPayrollPostAdvanceOpeningBalanceView,
    HRMPayrollReverseVoucherView,
    HRMPayrollBankAccountsView,
    HRMPayrollCashAccountsView,
    HRMPayrollChequeBooksView,
    HRMPayrollChequeLeavesView,
    HRMPayrollCostCentersView,
    HRMPayrollConfigStatusView,
    HRMPayrollVoucherStatusView,
    HRMPayrollRunVouchersView,
    HRMPayrollCostCenterCoverageView,
)

urlpatterns = [
    path('webhook/', WebhookReceiverView.as_view(), name='sync-webhook'),
    path('webhook/batch/', WebhookBatchReceiverView.as_view(), name='sync-webhook-batch'),
    path('company/lookup/', CompanyLookupView.as_view(), name='company-lookup'),

    path('hrm-signatory/create-approvals/', HRMSignatoryCreateApprovalsView.as_view(), name='hrm-signatory-create-approvals'),
    path('hrm-signatory/import-approvals/', HRMSignatoryImportApprovalsView.as_view(), name='hrm-signatory-import-approvals'),
    path('hrm-signatory/approve/', HRMSignatoryApproveView.as_view(), name='hrm-signatory-approve'),
    path('hrm-signatory/reject/', HRMSignatoryRejectView.as_view(), name='hrm-signatory-reject'),
    path('hrm-signatory/override-approve/', HRMSignatoryOverrideApproveView.as_view(), name='hrm-signatory-override-approve'),
    path('hrm-signatory/override-reject/', HRMSignatoryOverrideRejectView.as_view(), name='hrm-signatory-override-reject'),
    path('hrm-signatory/check-existing-layers/', HRMSignatoryCheckExistingLayersView.as_view(), name='hrm-signatory-check-existing-layers'),
    path('hrm-signatory/reset-approvals/', HRMSignatoryResetApprovalsView.as_view(), name='hrm-signatory-reset-approvals'),
    path('hrm-signatory/signatory-details/', HRMSignatoryDetailsView.as_view(), name='hrm-signatory-details'),
    path('hrm-signatory/signatory-history/', HRMSignatoryHistoryView.as_view(), name='hrm-signatory-history'),
    path('hrm-signatory/bulk/', HRMSignatoryBulkView.as_view(), name='hrm-signatory-bulk'),
    path('hrm-signatory/can-employee-action/', HRMSignatoryCanActView.as_view(), name='hrm-signatory-can-act'),
    path('hrm-signatory/employee-tasks/', HRMSignatoryEmployeeTasksView.as_view(), name='hrm-signatory-employee-tasks'),
    path('hrm-signatory/delete-approvals/', HRMSignatoryDeleteApprovalsView.as_view(), name='hrm-signatory-delete-approvals'),
    path('hrm-signatory/final-signatories/', HRMSignatoryFinalSignatoriesView.as_view(), name='hrm-signatory-final-signatories'),

    # Payroll accounting — HRM pays people, ERP records the movement. Writes are idempotent
    # on the HRM object id; the two GETs are HRM's preflight before it lets anyone press pay.
    path('hrm-payroll/post-accrual/', HRMPayrollPostAccrualView.as_view(), name='hrm-payroll-post-accrual'),
    path('hrm-payroll/post-disbursement/', HRMPayrollPostDisbursementView.as_view(), name='hrm-payroll-post-disbursement'),
    # An admin moved a payroll record to its correct salary location after the accrual
    # posted: one balanced voucher moves that employee's lines between cost centres.
    path('hrm-payroll/post-cost-center-reclass/', HRMPayrollPostCostCenterReclassView.as_view(), name='hrm-payroll-post-cost-center-reclass'),
    path('hrm-payroll/post-loan-disbursement/', HRMPayrollPostLoanDisbursementView.as_view(), name='hrm-payroll-post-loan-disbursement'),
    path('hrm-payroll/post-loan-settlement/', HRMPayrollPostLoanSettlementView.as_view(), name='hrm-payroll-post-loan-settlement'),
    path('hrm-payroll/post-advance-disbursement/', HRMPayrollPostAdvanceDisbursementView.as_view(), name='hrm-payroll-post-advance-disbursement'),
    # Paying out an approved batch of loans or advances: one voucher for the batch,
    # not one per employee. The single-disbursement routes above are unchanged.
    path('hrm-payroll/post-loan-disbursement-batch/', HRMPayrollPostLoanDisbursementBatchView.as_view(), name='hrm-payroll-post-loan-disbursement-batch'),
    path('hrm-payroll/post-advance-disbursement-batch/', HRMPayrollPostAdvanceDisbursementBatchView.as_view(), name='hrm-payroll-post-advance-disbursement-batch'),
    # Legacy debt brought onto the ledger. Run once per company from HRM's
    # backfill_employee_opening_balances; idempotent on the loan or advance id.
    path('hrm-payroll/post-loan-opening-balance/', HRMPayrollPostLoanOpeningBalanceView.as_view(), name='hrm-payroll-post-loan-opening-balance'),
    path('hrm-payroll/post-advance-opening-balance/', HRMPayrollPostAdvanceOpeningBalanceView.as_view(), name='hrm-payroll-post-advance-opening-balance'),
    # The batch forms of the same two postings, and the ones the backfill actually uses:
    # one voucher covering every legacy loan (or advance) instead of one voucher each.
    path('hrm-payroll/post-loan-opening-balance-batch/', HRMPayrollPostLoanOpeningBalanceBatchView.as_view(), name='hrm-payroll-post-loan-opening-balance-batch'),
    path('hrm-payroll/post-advance-opening-balance-batch/', HRMPayrollPostAdvanceOpeningBalanceBatchView.as_view(), name='hrm-payroll-post-advance-opening-balance-batch'),
    path('hrm-payroll/reverse-voucher/', HRMPayrollReverseVoucherView.as_view(), name='hrm-payroll-reverse-voucher'),
    path('hrm-payroll/bank-accounts/', HRMPayrollBankAccountsView.as_view(), name='hrm-payroll-bank-accounts'),
    # Pickers for the disbursement modal: which cash float, which cheque book, which cost
    # center. Each payment method needs a different one, which is why there are three.
    path('hrm-payroll/cash-accounts/', HRMPayrollCashAccountsView.as_view(), name='hrm-payroll-cash-accounts'),
    path('hrm-payroll/cheque-books/', HRMPayrollChequeBooksView.as_view(), name='hrm-payroll-cheque-books'),
    path('hrm-payroll/cheque-leaves/', HRMPayrollChequeLeavesView.as_view(), name='hrm-payroll-cheque-leaves'),
    path('hrm-payroll/cost-centers/', HRMPayrollCostCentersView.as_view(), name='hrm-payroll-cost-centers'),
    path('hrm-payroll/config-status/', HRMPayrollConfigStatusView.as_view(), name='hrm-payroll-config-status'),
    path('hrm-payroll/voucher-status/', HRMPayrollVoucherStatusView.as_view(), name='hrm-payroll-voucher-status'),
    path('hrm-payroll/run-vouchers/', HRMPayrollRunVouchersView.as_view(), name='hrm-payroll-run-vouchers'),
    path('hrm-payroll/cost-center-coverage/', HRMPayrollCostCenterCoverageView.as_view(), name='hrm-payroll-cost-center-coverage'),
]