"""
Service-authenticated endpoints HRM calls to put payroll money into the general ledger.

Writes — salary accrual, salary disbursement, loan disbursement, advance disbursement, the
two legacy opening-balance postings, and the reversal of any of them — plus the reads HRM
uses to preflight: the accounts and cheque books it may pay from, and whether this company is
configured to post at all.

The accounting itself lives in ``accounting/payroll_accounting/utils/``. These views only
resolve the company, hand the payload to a posting service inside a transaction, and turn
the result (or the failure) into HTTP. They live in ``sync_consumer`` because that is where
every other service-authenticated inbound HRM endpoint already lives.

Three things worth knowing before editing this file:

**Idempotency is the posting services' job, not this layer's.** Each service derives a
``JournalEntry.external_id`` from the HRM object id and returns the existing voucher rather
than posting a second one. That is what makes an HRM retry after a network timeout safe —
the case that actually happens, where ERP committed and HRM never heard back.

**The transaction is opened here, and every failure must leave it.** ``with
transaction.atomic()`` wraps only the posting call; the error handlers sit outside it. The
sibling ``hrm_signatory_views`` uses ``@transaction.atomic`` with the ``try`` inside, which
commits whatever ran before a caught exception. For a half-built voucher that is not
survivable, so the shape here is deliberately different.

**Errors are returned verbatim.** ``flatten_error`` preserves the actionable message the
resolvers wrote ("Set PayrollAccountingConfig.salary_payable", the list of employees needing
a cost center), and HRM surfaces it to whoever pressed the button. Do not replace these with
a generic "posting failed" — the whole point of the resolver messages is that they name the
one thing to go and fix.
"""

import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError, IntegrityError, transaction
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from rest_framework import status as STATUS
from rest_framework.exceptions import APIException, ValidationError as DRFValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from snapshot.models import CompanyModelSnapShot
from system_manager.error_flattener import flatten_error

from accounting.bank_management.models import BankAccount, BankAccountStatus
from accounting.models import JournalEntry
from accounting.payroll_accounting.models import PayrollAccountingConfig
from accounting.payroll_accounting.utils.config_resolver import (
    build_config_status, find_unassigned_employees, get_payroll_config, pin_payroll_locations,
)
from accounting.payroll_accounting.utils.employee_subsidiary_resolver import get_employees_by_id
from snapshot.models import EmployeeModelSnapshot
from accounting.payroll_accounting.utils.employee_advance_posting_service import (
    post_employee_advance_disbursement,
    post_employee_advance_disbursement_batch,
    post_employee_advance_opening_balance,
    post_employee_advance_opening_balance_batch,
)
from accounting.payroll_accounting.utils.employee_loan_posting_service import (
    post_employee_loan_disbursement,
    post_employee_loan_disbursement_batch,
    post_employee_loan_opening_balance,
    post_employee_loan_opening_balance_batch,
    post_employee_loan_settlement,
)
from accounting.payroll_accounting.utils.payroll_accrual_posting_service import (
    post_payroll_accrual,
)
from accounting.payroll_accounting.utils.payroll_disbursement_posting_service import (
    post_payroll_disbursement,
)
from accounting.payroll_accounting.utils.posting_reversal_service import (
    reverse_payroll_voucher,
)
from accounting.payroll_accounting.utils.posting_support import entry_debit_total
from accounting.payroll_accounting.utils.payroll_cost_center_reclass_service import (
    NothingToPost,
    post_payroll_cost_center_reclass,
)

from . import instance_pairing
from .authentication import ServiceAuthentication
from sync_consumer.authentication import IsVerifiedService

logger = logging.getLogger(__name__)


def _get_company(data):
    """
    Resolve the company from an HRM payload.

    HRM knows itself by its own company id, so ``company_reference_id`` is the canonical
    field and is matched against ``CompanyModelSnapShot.reference_id`` — the same identity
    the signatory endpoints resolve on. ``company_id`` is accepted as an alias because that
    is what ``hrm_signatory_views`` named it, and a caller copying the working call shape
    from there should not get a 400 for it.

    An ERP uuid is accepted too, because that is what the ERP-side config screens hand out
    and someone will eventually paste one. Reference ids are HRM integers, so the two can
    never be confused for each other.
    """
    company_ref = data.get('company_reference_id') or data.get('company_id')
    if not company_ref:
        raise DjangoValidationError(
            "'company_reference_id' is required (the HRM company id)."
        )
    company_ref = str(company_ref)

    company = CompanyModelSnapShot.objects.filter(
        reference_id=company_ref, reference_source='hrm',
    ).first()
    if not company and _looks_like_uuid(company_ref):
        company = CompanyModelSnapShot.objects.filter(id=company_ref).first()
    if not company:
        raise DjangoValidationError(
            f"No company snapshot found for company_reference_id={company_ref}. "
            "Has the company synced to ERP yet?"
        )
    return company


def _looks_like_uuid(value):
    import uuid as _uuid

    try:
        _uuid.UUID(str(value))
        return True
    except (ValueError, AttributeError, TypeError):
        return False


def _voucher_payload(entry, amount):
    """
    The shape HRM stores in its ``ERPVoucherReference`` row.

    ``amount`` goes out as a string: DRF's JSON renderer turns Decimal into float, and a
    float is not a thing to carry money in across a service boundary.

    ``status`` matters more than it used to. Payroll vouchers rest at SUBMITTED until
    finance posts them, so HRM must store what ERP actually says rather than assuming the
    voucher is live — "raised" and "in the ledger" are different facts and HRM's screens
    have to be able to tell them apart.

    The instrument ids are present only where a method produced one: a cheque for CHEQUE, a
    bank transaction for BANK, neither for CASH. They let HRM link straight to the cheque
    that was written rather than only to the voucher that says one was.
    """
    payload = {
        'voucher_no': entry.doc_no,
        'journal_entry_id': str(entry.pk),
        'status': entry.status,
        'voucher_date': entry.date.isoformat() if entry.date else None,
        'posted_at': entry.created_at.isoformat() if entry.created_at else None,
        'amount': str(amount),
        'external_id': entry.external_id,
    }

    # Set by post_employee_control_disbursement for the single-employee vouchers. Payroll
    # batches can produce many of each, so those are read back from the voucher instead.
    cheque = getattr(entry, '_payroll_cheque', None)
    if cheque is not None:
        payload['cheque_id'] = str(cheque.pk)
        payload['cheque_number'] = cheque.cheque_number
        payload['cheque_status'] = cheque.status

    bank_txn = getattr(entry, '_payroll_bank_transaction', None)
    if bank_txn is not None:
        payload['bank_transaction_id'] = str(bank_txn.pk)
        payload['bank_transaction_no'] = bank_txn.txn_no

    # Whether the voucher entered the maker-checker queue or is waiting to be posted by
    # hand. HRM shows this verbatim: "awaiting approval — 2 layers" and "no chain
    # configured, post it manually" are different situations and a user acts differently
    # on each.
    approval = getattr(entry, '_payroll_approval', None)
    if approval is not None:
        payload['approval_routed'] = approval.get('routed', False)
        payload['approval_detail'] = approval.get('reason', '')
        payload['approval_layers'] = approval.get('layers', 0)

    return payload


def _unwind_payload(reversal, original):
    """
    What the reversal did to the voucher's instruments, if anything.

    The reversal service stamps its result onto whichever entry it hands back — the mirror
    when one was posted, the archived original when none was. Absent for an
    ALREADY_REVERSED retry, which did no work by definition.
    """
    for candidate in (reversal, original):
        unwound = getattr(candidate, '_payroll_unwound', None)
        if unwound:
            return {
                'cheques_unwound': unwound.get('cheques') or [],
                'bank_transactions_unwound': unwound.get('bank_transactions') or [],
                'needs_attention': unwound.get('needs_attention') or [],
                'unwind_errors': unwound.get('errors') or [],
            }
    return {}


class InstanceMismatchRefused(APIException):
    status_code = STATUS.HTTP_409_CONFLICT
    default_code = instance_pairing.CODE


@method_decorator(csrf_exempt, name='dispatch')
class HRMPayrollBaseView(APIView):
    authentication_classes = [ServiceAuthentication]
    # HMAC service auth is the security control here — the project default IsAuthenticated
    # would 403 a service call, which has no ERP user session. Same as WebhookReceiverView.
    permission_classes = [IsVerifiedService]

    # Named by the subclass so failures are greppable to one endpoint.
    log_label = 'hrm-payroll'

    def initial(self, request, *args, **kwargs):
        # After authentication, so only a verified HRM gets to pair with this database.
        super().initial(request, *args, **kwargs)
        try:
            instance_pairing.check_peer(request.headers.get(instance_pairing.HEADER))
        except instance_pairing.InstanceMismatch as e:
            logger.error("%s refused: %s", self.log_label, e)
            raise InstanceMismatchRefused(
                {'success': False, 'error': str(e), 'code': instance_pairing.CODE})

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        # HRM checks this the same way, so an HRM pointed at the wrong ERP finds out too.
        try:
            response[instance_pairing.HEADER] = instance_pairing.own_instance_id()
        except Exception:
            logger.exception("%s could not stamp the instance header", self.log_label)
        return response

    def _error(self, e, code=STATUS.HTTP_400_BAD_REQUEST):
        return Response({'success': False, 'error': flatten_error(e)}, status=code)

    def _post_voucher(self, service, **kwargs):
        """
        Run one posting service in its own transaction and render the result.

        The atomic block contains only the posting call. Any exception leaves it before it
        is caught, so a voucher that failed halfway is rolled back rather than committed in
        pieces — an accounting record that exists but does not balance is worse than none.
        """
        try:
            with transaction.atomic():
                entry, amount = service(**kwargs)
            return Response(
                {'success': True, **_voucher_payload(entry, amount)},
                status=STATUS.HTTP_200_OK,
            )
        except (DjangoValidationError, DRFValidationError) as e:
            # Configuration and payload problems: actionable, and the message says how.
            logger.warning("%s refused: %s", self.log_label, flatten_error(e))
            return self._error(e)
        except IntegrityError as e:
            logger.error("%s conflicted: %s", self.log_label, e, exc_info=True)
            return self._error(e, STATUS.HTTP_409_CONFLICT)
        except DatabaseError as e:
            logger.error("%s database error: %s", self.log_label, e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        except Exception as e:
            logger.error("%s failed: %s", self.log_label, e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    def _post_batch_voucher(self, service, **kwargs):
        """
        The batch counterpart of ``_post_voucher``: one voucher covering many HRM objects.

        Differs in two ways, and the caller has to be told about both.

        **The voucher may legitimately not exist.** A batch whose every member is already
        covered by a standing voucher has nothing to post. That is the ordinary outcome of
        re-running a finished backfill, so it answers 200 with ``voucher_no: null`` rather
        than an error — the same idempotency contract the single-object endpoints have,
        applied to a set instead of to one object.

        **The per-member outcome comes back.** HRM records a voucher reference row per
        member, so it has to know which ones landed on the voucher and which were skipped
        and why. That is ``items``; without it HRM would assume the whole batch succeeded
        and mark skipped rows as posted.
        """
        try:
            with transaction.atomic():
                entry, amount, items = service(**kwargs)
            if entry is None:
                return Response(
                    {
                        'success': True,
                        'voucher_no': None,
                        'journal_entry_id': None,
                        'status': None,
                        'amount': '0.00',
                        'items': items,
                        'detail': (
                            'Every item in this batch is already covered by a voucher that '
                            'still stands; nothing was posted.'
                        ),
                    },
                    status=STATUS.HTTP_200_OK,
                )
            # A disbursement batch that mixes payment methods posts one voucher per method
            # (see post_employee_control_disbursement_batch). The top-level fields describe
            # the first; ``vouchers`` lists them all, and each item names its own.
            vouchers = getattr(entry, '_payroll_vouchers', None) or [entry]
            return Response(
                {
                    'success': True,
                    **_voucher_payload(entry, amount),
                    'batch_id': getattr(entry, '_payroll_batch_id', ''),
                    'items': items,
                    'vouchers': [
                        _voucher_payload(voucher, entry_debit_total(voucher))
                        for voucher in vouchers
                    ],
                },
                status=STATUS.HTTP_200_OK,
            )
        except (DjangoValidationError, DRFValidationError) as e:
            logger.warning("%s refused: %s", self.log_label, flatten_error(e))
            return self._error(e)
        except IntegrityError as e:
            logger.error("%s conflicted: %s", self.log_label, e, exc_info=True)
            return self._error(e, STATUS.HTTP_409_CONFLICT)
        except DatabaseError as e:
            logger.error("%s database error: %s", self.log_label, e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        except Exception as e:
            logger.error("%s failed: %s", self.log_label, e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


# =============================================================================
# WRITES
# =============================================================================

class HRMPayrollPostAccrualView(HRMPayrollBaseView):
    """
    POST — recognise a month's salary expense and the liability to each employee.

    Body: ``company_reference_id``, ``payroll_run_id``, ``run_label``, ``accrual_date``,
    ``reference``, and ``employees[]`` carrying each person's earnings, net pay, tax,
    deductions and any loan/advance recovery. See ``post_payroll_accrual`` for the full
    field list.

    Called from a Celery task on the HRM side rather than inline in the approval, because
    the approval itself arrives over a blocking ERP→HRM call and posting from inside it
    would need a second free ERP worker to answer. Idempotent on ``payroll_run_id``.
    """

    log_label = 'hrm-payroll post-accrual'

    def post(self, request):
        try:
            company = _get_company(request.data)
        except DjangoValidationError as e:
            return self._error(e)
        return self._post_voucher(
            post_payroll_accrual, company=company, payload=request.data,
        )


class HRMPayrollPostCostCenterReclassView(HRMPayrollBaseView):
    """
    POST — move one payroll record's accrual (and its disbursements' salary payable) from
    the cost centre it was posted to onto the one its corrected salary location resolves to.

    See ``post_payroll_cost_center_reclass``. Idempotent on (run, record, change). A request
    with nothing to move answers 200 with ``outcome`` NO_CHANGE or NOTHING_TO_RECLASS and no
    voucher, so HRM can record the change as settled.
    """

    log_label = 'hrm-payroll post-cost-center-reclass'

    def post(self, request):
        try:
            company = _get_company(request.data)
        except DjangoValidationError as e:
            return self._error(e)
        try:
            with transaction.atomic():
                entry, amount = post_payroll_cost_center_reclass(
                    company=company, payload=request.data,
                )
        except NothingToPost as e:
            return Response({'success': True, 'outcome': e.outcome, 'detail': e.message,
                             'voucher_no': None, 'journal_entry_id': None},
                            status=STATUS.HTTP_200_OK)
        except (DjangoValidationError, DRFValidationError) as e:
            logger.warning("%s refused: %s", self.log_label, flatten_error(e))
            return self._error(e)
        except Exception as e:
            logger.error("%s failed: %s", self.log_label, e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        return Response({'success': True, 'outcome': 'POSTED', **_voucher_payload(entry, amount)},
                        status=STATUS.HTTP_200_OK)


class HRMPayrollPostDisbursementView(HRMPayrollBaseView):
    """
    POST — settle the accrued liability and take the money out of wherever it came from.

    Body adds ``batch_seq``, ``payment_date``, batch-default ``erp_bank_account_id`` /
    ``erp_cash_account_id`` and an optional ``cheque`` block to the accrual's identifiers,
    with ``employees[]`` carrying net pay, payment method, and optional per-employee account
    overrides. See ``post_payroll_disbursement`` for the full shape.

    A batch may mix methods and accounts; employees are grouped by what actually pays them
    and each group credits its own ledger line, so every account's balance stays true. BANK
    groups also produce a ``BankTransaction`` and CHEQUE groups real ``Cheque`` rows.

    ``batch_seq`` is what makes partial payment work: each disbursement is its own voucher,
    and re-sending the same batch returns the first one instead of paying twice. HRM calls
    this synchronously and blocks on it — if it fails, the run is not marked paid.
    """

    log_label = 'hrm-payroll post-disbursement'

    def post(self, request):
        try:
            company = _get_company(request.data)
        except DjangoValidationError as e:
            return self._error(e)
        return self._post_voucher(
            post_payroll_disbursement, company=company, payload=request.data,
        )


class HRMPayrollPostLoanDisbursementView(HRMPayrollBaseView):
    """
    POST — pay out an approved employee loan.

    Body: ``company_reference_id``, ``loan_disbursement_id``, ``employee_id``, ``amount``,
    ``disbursement_date``, ``payment_method``, optional ``erp_bank_account_id`` and
    ``reference``.

    Debits the loan receivable tagged to the employee, credits bank or cash. Repayment is a
    credit inside the monthly accrual, so there is no separate recovery voucher.
    """

    log_label = 'hrm-payroll post-loan-disbursement'

    def post(self, request):
        try:
            company = _get_company(request.data)
        except DjangoValidationError as e:
            return self._error(e)
        return self._post_voucher(
            post_employee_loan_disbursement, company=company, payload=request.data,
        )


class HRMPayrollPostLoanSettlementView(HRMPayrollBaseView):
    """
    POST — record money an employee paid back against a loan outside payroll.

    Body: ``company_reference_id``, ``loan_settlement_receipt_id``, ``employee_id``,
    ``principal_amount``, ``interest_amount``, ``receipt_date``, ``payment_method`` and the
    optional account, cheque and reference fields.

    Debits bank or cash, credits the loan receivable tagged to the employee, and credits
    interest income for any interest. HRM calls this synchronously and blocks on it: if it
    fails, the loan balance does not move.
    """

    log_label = 'hrm-payroll post-loan-settlement'

    def post(self, request):
        try:
            company = _get_company(request.data)
        except DjangoValidationError as e:
            return self._error(e)
        return self._post_voucher(
            post_employee_loan_settlement, company=company, payload=request.data,
        )


class HRMPayrollPostAdvanceDisbursementView(HRMPayrollBaseView):
    """
    POST — pay out an approved salary advance. Same shape as the loan endpoint, with
    ``advance_disbursement_id`` as the identifier.

    A separate control account from loans, so the two can be aged and reported apart: an
    advance is recovered from the next run, a loan over many.
    """

    log_label = 'hrm-payroll post-advance-disbursement'

    def post(self, request):
        try:
            company = _get_company(request.data)
        except DjangoValidationError as e:
            return self._error(e)
        return self._post_voucher(
            post_employee_advance_disbursement, company=company, payload=request.data,
        )


class HRMPayrollPostLoanDisbursementBatchView(HRMPayrollBaseView):
    """
    POST — pay out many approved loans on one voucher per payment method.

    Body: ``company_reference_id``, ``disbursement_date``, batch-default ``payment_method`` /
    ``erp_bank_account_id`` / ``erp_cash_account_id`` / ``cheque``, and ``items[]`` of
    ``{loan_disbursement_id, employee_id, amount, hrm_parent_id, ...}`` with optional
    per-employee overrides of the method and account.

    The single-disbursement endpoint above is unchanged and remains the right shape for one
    payment made deliberately. This is for paying an approved batch, where a voucher each
    would be hundreds of vouchers for one act of paying people. Each payment method gets its
    own voucher under that method's payment voucher type (the same bank / cash / cheque
    journals salary uses), all posted in this one request; within a method, employees are
    grouped by the account that pays them. Cheque items still get a cheque each.

    Idempotent on a digest of the batch's members, and each member is checked against the
    vouchers already standing, so no disbursement can be paid on two vouchers. ``items`` in
    the response carries each member's outcome and whatever instrument was created for it.
    """

    log_label = 'hrm-payroll post-loan-disbursement-batch'

    def post(self, request):
        try:
            company = _get_company(request.data)
        except DjangoValidationError as e:
            return self._error(e)
        return self._post_batch_voucher(
            post_employee_loan_disbursement_batch,
            company=company, payload=request.data,
        )


class HRMPayrollPostAdvanceDisbursementBatchView(HRMPayrollBaseView):
    """
    POST — the advance counterpart, keyed on ``advance_disbursement_id``.
    """

    log_label = 'hrm-payroll post-advance-disbursement-batch'

    def post(self, request):
        try:
            company = _get_company(request.data)
        except DjangoValidationError as e:
            return self._error(e)
        return self._post_batch_voucher(
            post_employee_advance_disbursement_batch,
            company=company, payload=request.data,
        )


class HRMPayrollPostLoanOpeningBalanceView(HRMPayrollBaseView):
    """
    POST — bring a legacy loan's outstanding principal onto the ledger.

    Body: ``company_reference_id``, ``loan_id``, ``employee_id``, ``amount`` (outstanding,
    not originally disbursed), ``as_of_date``, optional ``reference``.

    For loans paid out before this integration existed, which have no disbursement voucher
    and therefore no receivable — while payroll credits that receivable every month as it
    recovers them. Debits the loan receivable tagged to the employee and credits the
    configured opening-balance account. Idempotent on ``loan_id``, so re-running the backfill
    is safe.
    """

    log_label = 'hrm-payroll post-loan-opening-balance'

    def post(self, request):
        try:
            company = _get_company(request.data)
        except DjangoValidationError as e:
            return self._error(e)
        return self._post_voucher(
            post_employee_loan_opening_balance, company=company, payload=request.data,
        )


class HRMPayrollPostAdvanceOpeningBalanceView(HRMPayrollBaseView):
    """
    POST — bring a legacy advance's unrecovered balance onto the ledger.

    Same shape as the loan endpoint with ``advance_id`` as the identifier. Covers both
    advances disbursed before the integration and HRM's legacy ``PAID`` status, which counts
    as disbursed but has no ``AdvanceDisbursement`` row behind it.
    """

    log_label = 'hrm-payroll post-advance-opening-balance'

    def post(self, request):
        try:
            company = _get_company(request.data)
        except DjangoValidationError as e:
            return self._error(e)
        return self._post_voucher(
            post_employee_advance_opening_balance, company=company, payload=request.data,
        )


class HRMPayrollPostLoanOpeningBalanceBatchView(HRMPayrollBaseView):
    """
    POST — bring a whole batch of legacy loans onto the ledger in **one** voucher.

    Body: ``company_reference_id``, ``as_of_date``, optional ``batch_id`` and ``reference``,
    and ``items[]`` of ``{loan_id, employee_id, amount, reference?}``.

    The single-loan endpoint above still exists and is unchanged. This one exists because the
    backfill that calls it is not a one-loan operation: a company with four hundred staff was
    producing four hundred separate vouchers for a single accounting event, all of them
    landing in the same approval queue. One employee-tagged debit line per loan keeps the
    sub-ledger exact; only the contra side merges.

    Idempotent twice over. The voucher keys on a digest of the batch's members, so an exact
    retry returns the voucher already posted; and any member already covered by a standing
    voucher is dropped before lines are built, so two overlapping batches cannot debit the
    same loan twice. The per-member outcome comes back in ``items``.
    """

    log_label = 'hrm-payroll post-loan-opening-balance-batch'

    def post(self, request):
        try:
            company = _get_company(request.data)
        except DjangoValidationError as e:
            return self._error(e)
        return self._post_batch_voucher(
            post_employee_loan_opening_balance_batch,
            company=company, payload=request.data,
        )


class HRMPayrollPostAdvanceOpeningBalanceBatchView(HRMPayrollBaseView):
    """
    POST — the advance counterpart of the loan opening-balance batch, keyed on ``advance_id``.

    Covers both advances disbursed before the integration and HRM's legacy ``PAID`` status,
    which counts as disbursed but has no ``AdvanceDisbursement`` row behind it.
    """

    log_label = 'hrm-payroll post-advance-opening-balance-batch'

    def post(self, request):
        try:
            company = _get_company(request.data)
        except DjangoValidationError as e:
            return self._error(e)
        return self._post_batch_voucher(
            post_employee_advance_opening_balance_batch,
            company=company, payload=request.data,
        )


class HRMPayrollReverseVoucherView(HRMPayrollBaseView):
    """
    POST ``{company_reference_id, source_type, hrm_object_id, batch_seq?, reversal_date?,
    reason?, release_key?}`` — undo a posted voucher.

    ``source_type`` is one of PAYROLL_ACCRUAL, PAYROLL_DISB, EMP_LOAN_DISB, EMP_ADV_DISB,
    EMP_LOAN_SETTLE;
    ERP rebuilds the idempotency key from it and HRM's own object id, so the key format
    stays owned by one side. ``batch_seq`` is required for PAYROLL_DISB, whose vouchers are
    per payment batch.

    Reversal posts a mirror voucher rather than deleting anything, so both stay in the
    ledger. The outcome says which of three things happened:

      ``REVERSED``          — mirror posted, original flipped to REVERSED
      ``CANCELLED``         — the voucher had never reached the GL, so it was ARCHIVED and
                              its idempotency key released; no mirror exists to point at
      ``ALREADY_REVERSED``  — nothing to do; the retry-safe answer, not an error

    ``release_key`` frees the idempotency key so a corrected version of the same HRM object
    can be posted again. Off by default: after a plain cancellation the key should stay
    occupied, so a stray retry finds the reversed voucher instead of posting a fresh one.
    It has no effect on the CANCELLED path, which always releases — an unposted voucher
    leaves nothing behind worth protecting from a retry.
    """

    log_label = 'hrm-payroll reverse-voucher'

    def post(self, request):
        try:
            company = _get_company(request.data)
        except DjangoValidationError as e:
            return self._error(e)

        data = request.data
        try:
            with transaction.atomic():
                reversal, original, outcome = reverse_payroll_voucher(
                    company=company,
                    source_type=data.get('source_type'),
                    hrm_object_id=data.get('hrm_object_id'),
                    batch_seq=data.get('batch_seq'),
                    # How a consolidated voucher is named: its key is a digest of its
                    # members, so no single member id can address it.
                    journal_entry_id=data.get('journal_entry_id'),
                    reversal_date=data.get('reversal_date'),
                    reason=data.get('reason'),
                    release_key=bool(data.get('release_key', False)),
                )
            return Response(
                {
                    'success': True,
                    'outcome': outcome,
                    # None when the voucher was cancelled rather than reversed — there is
                    # no mirror, so HRM must not store one. `reversed_entry_id` still
                    # names the archived original, which is what stays readable.
                    'voucher_no': reversal.doc_no if reversal else None,
                    'journal_entry_id': str(reversal.pk) if reversal else None,
                    'reversed_entry_id': str(original.pk) if original else None,
                    'reversed_voucher_no': original.doc_no if original else None,
                    # What happened to the cheques and bank transactions the voucher
                    # carried. `needs_attention` names anything a person still has to deal
                    # with at the bank — a cheque already presented cannot be un-presented
                    # from here, and HRM must be able to say so rather than reporting a
                    # clean reversal.
                    **_unwind_payload(reversal, original),
                },
                status=STATUS.HTTP_200_OK,
            )
        except (DjangoValidationError, DRFValidationError) as e:
            logger.warning("%s refused: %s", self.log_label, flatten_error(e))
            return self._error(e)
        except IntegrityError as e:
            logger.error("%s conflicted: %s", self.log_label, e, exc_info=True)
            return self._error(e, STATUS.HTTP_409_CONFLICT)
        except DatabaseError as e:
            logger.error("%s database error: %s", self.log_label, e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
        except Exception as e:
            logger.error("%s failed: %s", self.log_label, e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


# =============================================================================
# READS — HRM's preflight
# =============================================================================

class HRMPayrollBankAccountsView(HRMPayrollBaseView):
    """
    GET ``?company_reference_id=`` — the bank accounts this company may pay salary from.

    Feeds HRM's account picker. Only accounts with a tagged ledger account are listed:
    without one there is no GL account to credit, so offering it would produce a failure at
    the moment of paying rather than an absence at the moment of choosing.

    ``is_default`` marks the config's default, so HRM can preselect it and send no
    ``erp_bank_account_id`` at all.

    Each row also carries what a salary advice letter needs to address the branch —
    ``bank_short``, ``branch_city``, ``routing_number`` and ``swift_code`` — so HRM can
    derive the letter's bank block from the account instead of having it typed. Note
    ``branch_city`` is the *account's* city: a branch has an address but no city column,
    and the account is where the mandate's address is actually recorded.
    """

    log_label = 'hrm-payroll bank-accounts'

    def get(self, request):
        try:
            company = _get_company(request.query_params)
            config = PayrollAccountingConfig.objects.filter(company=company).first()
            default_id = config.default_payroll_bank_account_id if config else None

            accounts = (
                BankAccount.objects
                .select_related('bank', 'branch', 'currency', 'tagged_ledger_account')
                .filter(
                    company=company,
                    is_active=True,
                    status=BankAccountStatus.ACTIVE,
                    tagged_ledger_account__isnull=False,
                )
                .order_by('bank__name', 'account_number')
            )

            return Response(
                {
                    'success': True,
                    'company_id': str(company.id),
                    'company_reference_id': company.reference_id,
                    'default_bank_account_id': str(default_id) if default_id else None,
                    'bank_accounts': [
                        {
                            'id': str(account.id),
                            'bank_name': account.bank.name if account.bank_id else '',
                            'bank_short': account.bank.short_name if account.bank_id else '',
                            'swift_code': account.bank.swift_code if account.bank_id else '',
                            'branch_name': account.branch_name,
                            # The account's own city — see the class docstring.
                            'branch_city': account.city or '',
                            # Blank for an account whose branch was typed rather than picked.
                            'routing_number': (
                                account.branch.bank_routing if account.branch_id else ''),
                            'account_name': account.account_name,
                            'account_number': account.account_number,
                            'account_type': account.account_type,
                            'currency': account.currency.code if account.currency_id else None,
                            'ledger_account_code': account.tagged_ledger_account.code,
                            'ledger_account_name': account.tagged_ledger_account.name,
                            'is_default': account.id == default_id,
                        }
                        for account in accounts
                    ],
                },
                status=STATUS.HTTP_200_OK,
            )
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("%s failed: %s", self.log_label, e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class HRMPayrollCashAccountsView(HRMPayrollBaseView):
    """
    GET ``?company_reference_id=`` — the cash-on-hand accounts salary may be paid out of.

    Feeds the cash picker beside the bank one. A company with several physical floats — a
    site office paying its own workers is not drawing on head office's cash — needs to say
    which, or neither account can be counted against what it holds.

    Candidates are the company's active, postable ASSET accounts whose code or name marks
    them as cash. That is a heuristic, deliberately: ERP has no "this is a cash account"
    flag, and inventing one here would mean a migration and a setup step to solve a picker.
    The configured default is always included and always first, so the ordinary case needs
    no searching at all.
    """

    log_label = 'hrm-payroll cash-accounts'

    #: Substrings that mark an account as holding physical cash. Matched case-insensitively
    #: against the account name.
    CASH_HINTS = ('cash',)

    def get(self, request):
        try:
            from django.db.models import Q

            from accounting.models import Account

            company = _get_company(request.query_params)
            config = PayrollAccountingConfig.objects.filter(company=company).first()
            default_id = config.default_cash_account_id if config else None

            name_filter = Q()
            for hint in self.CASH_HINTS:
                name_filter |= Q(name__icontains=hint)
            if default_id:
                # The configured default belongs on the list whatever it is called.
                name_filter |= Q(id=default_id)

            accounts = (
                Account.objects
                .filter(company=company, is_active=True, is_header=False,
                        account_type='ASSET')
                .filter(name_filter)
                .order_by('code')
            )

            return Response(
                {
                    'success': True,
                    'company_id': str(company.id),
                    'company_reference_id': company.reference_id,
                    'default_cash_account_id': str(default_id) if default_id else None,
                    'cash_accounts': [
                        {
                            'id': str(account.id),
                            'code': account.code,
                            'name': account.name,
                            'account_type': account.account_type,
                            'is_default': account.id == default_id,
                        }
                        for account in accounts
                    ],
                },
                status=STATUS.HTTP_200_OK,
            )
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("%s failed: %s", self.log_label, e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class HRMPayrollChequeBooksView(HRMPayrollBaseView):
    """
    GET ``?company_reference_id=&bank_account_id=`` — cheque books with leaves left.

    Feeds the cheque-book picker in HRM's disbursement modal. Books with no free leaf are
    left out entirely rather than listed and refused: a picker that offers something which
    cannot be chosen is a worse answer than a short list.

    Which books qualify is ``drawable_cheque_books`` — the same account conditions as
    ``HRMPayrollBankAccountsView`` (active, ACTIVE status, tagged ledger), shared with the
    posting guard so the list and the posting cannot disagree. With ``bank_account_id`` the
    list is that account's drawable books only, so picking "Drawn On" first narrows it.

    ``next_cheque_number`` is what the cheque will actually be numbered if the user leaves
    the number blank, so the modal can show it before anything is committed.
    """

    log_label = 'hrm-payroll cheque-books'

    def get(self, request):
        try:
            from accounting.cheque_management.models import ChequeLeafStatus
            from accounting.payroll_accounting.utils.payment_mechanism import (
                drawable_cheque_books,
            )

            company = _get_company(request.query_params)
            bank_account_id = request.query_params.get('bank_account_id')

            books = (
                drawable_cheque_books(company)
                .select_related('bank_account', 'bank_account__bank')
                .order_by('bank_account__account_number', 'cheque_book_no')
            )
            if bank_account_id:
                books = books.filter(bank_account_id=bank_account_id)

            rows = []
            for book in books:
                leaves = book.leaves.filter(status=ChequeLeafStatus.AVAILABLE)
                next_leaf = leaves.order_by('numeric_number').first()
                if next_leaf is None:
                    continue
                rows.append({
                    'id': str(book.id),
                    'cheque_book_no': book.cheque_book_no,
                    'bank_account_id': str(book.bank_account_id),
                    'bank_name': (
                        book.bank_account.bank.name if book.bank_account.bank_id else ''
                    ),
                    'account_number': book.bank_account.account_number,
                    'available_leaves': leaves.count(),
                    'next_cheque_number': next_leaf.cheque_page_number,
                })

            return Response(
                {
                    'success': True,
                    'company_id': str(company.id),
                    'company_reference_id': company.reference_id,
                    'cheque_books': rows,
                },
                status=STATUS.HTTP_200_OK,
            )
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("%s failed: %s", self.log_label, e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class HRMPayrollChequeLeavesView(HRMPayrollBaseView):
    """
    GET ``?company_reference_id=&cheque_book_id=`` — the free pages of one cheque book.

    Lets HRM's disburse window choose *which* page a cheque is written on, rather than
    always the next free one: a book is sometimes used out of order (a spoilt page, a page
    kept back for a particular payee), and the leaf id chosen here is what posting writes
    the cheque on. Ordered by page number, so the first row is the page the book would
    have used anyway.

    The book must be drawable (see ``drawable_cheque_books``), the same rule the book
    picker and the posting guard use.
    """

    log_label = 'hrm-payroll cheque-leaves'

    def get(self, request):
        try:
            from accounting.cheque_management.models import ChequeLeafStatus
            from accounting.payroll_accounting.utils.payment_mechanism import (
                drawable_cheque_books,
            )

            company = _get_company(request.query_params)
            book_id = request.query_params.get('cheque_book_id')
            if not book_id:
                raise DjangoValidationError('cheque_book_id is required.')

            book = drawable_cheque_books(company).filter(pk=book_id).first()
            if book is None:
                raise DjangoValidationError(
                    f'Cheque book {book_id} is not a drawable book of this company.')

            leaves = [
                {
                    'id': leaf.pk,
                    'cheque_page_number': leaf.cheque_page_number,
                    'numeric_number': leaf.numeric_number,
                }
                for leaf in (book.leaves.filter(status=ChequeLeafStatus.AVAILABLE)
                             .order_by('numeric_number'))
            ]
            return Response(
                {
                    'success': True,
                    'company_id': str(company.id),
                    'cheque_book_id': str(book.pk),
                    'cheque_book_no': book.cheque_book_no,
                    'leaves': leaves,
                },
                status=STATUS.HTTP_200_OK,
            )
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("%s failed: %s", self.log_label, e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class HRMPayrollCostCentersView(HRMPayrollBaseView):
    """
    GET ``?company_reference_id=&location_reference_id=`` — cost centers and their projects.

    Two callers. The disbursement modal uses it to override where a payment is booked — a
    loan to someone on secondment belongs to the project bearing the cost, not to wherever
    their employee record still points. The cheque flow needs it because ``Cheque`` requires
    a project, and a cost center is where that project is derived from.
    """

    log_label = 'hrm-payroll cost-centers'

    def get(self, request):
        try:
            from cost_center.models import CostCenter

            company = _get_company(request.query_params)
            location_reference_id = request.query_params.get('location_reference_id')

            centers = (
                CostCenter.objects
                .select_related('cost_center_project', 'cost_center_location')
                .filter(company=company, is_active=True)
                .order_by('cost_center_name')
            )
            if location_reference_id:
                # Employees carry HRM's location id; ERP mirrors it as `reference_id`.
                centers = centers.filter(
                    cost_center_location__reference_id=location_reference_id,
                )

            return Response(
                {
                    'success': True,
                    'company_id': str(company.id),
                    'company_reference_id': company.reference_id,
                    'cost_centers': [
                        {
                            'id': str(center.id),
                            'name': center.cost_center_name,
                            'short_name': center.short_name or '',
                            'center_kind': center.center_kind,
                            'location_name': (
                                center.cost_center_location.location_name
                                if center.cost_center_location_id else None
                            ),
                            'project_id': (
                                str(center.cost_center_project_id)
                                if center.cost_center_project_id else None
                            ),
                            'project_name': (
                                getattr(center.cost_center_project, 'project_name', None)
                                if center.cost_center_project_id else None
                            ),
                        }
                        for center in centers
                    ],
                },
                status=STATUS.HTTP_200_OK,
            )
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("%s failed: %s", self.log_label, e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class HRMPayrollVoucherStatusView(HRMPayrollBaseView):
    """
    GET ``?company_reference_id=&journal_entry_ids=<uuid>,<uuid>`` — where these
    vouchers currently stand.

    HRM records a voucher's status at the moment it posts one and has, until now, had no
    way to hear about it again. But that first status is the *least* final thing about a
    payroll voucher: it is raised SUBMITTED and sits there until a finance user posts it,
    which happens in ERP, days later, with nothing sent back. HRM's run page consequently
    went on reporting "awaiting posting" for a voucher that had been in the ledger for a
    week, and no amount of reloading fixed it — the staleness was in the database, not the
    browser.

    A read rather than a push on purpose. A webhook would have to be delivered, retried and
    de-duplicated to be trusted, and would still leave HRM wrong whenever one was missed.
    Asking is idempotent, self-healing, and answers for the rows on screen right now.

    Scoped to the company, so one tenant cannot read another's vouchers by guessing a uuid.
    Unknown ids are simply absent from the response rather than an error: a voucher deleted
    in ERP is a thing HRM has to be able to survive being told about.
    """

    log_label = 'hrm-payroll voucher-status'

    #: How many ids one call may ask about. A payroll run has an accrual plus a voucher per
    #: payment batch — a few dozen at the very most — so this is a guard against a
    #: malformed caller, not a paging limit.
    MAX_IDS = 200

    def get(self, request):
        try:
            company = _get_company(request.query_params)
            raw = (request.query_params.get('journal_entry_ids')
                   or request.query_params.get('journal_entry_id') or '')
            ids = [part.strip() for part in str(raw).split(',') if part.strip()]
            # Non-uuids would make the queryset raise rather than return nothing, and HRM
            # may hold a blank id for a voucher whose posting failed.
            ids = [value for value in ids if _looks_like_uuid(value)][:self.MAX_IDS]

            entries = (JournalEntry.objects
                       .filter(company=company, pk__in=ids)
                       .only('id', 'doc_no', 'status', 'date', 'created_at')
                       if ids else JournalEntry.objects.none())

            return Response(
                {
                    'success': True,
                    'company_reference_id': company.reference_id,
                    'vouchers': [
                        {
                            'journal_entry_id': str(entry.pk),
                            'voucher_no': entry.doc_no or '',
                            'status': entry.status,
                            'voucher_date': entry.date.isoformat() if entry.date else None,
                        }
                        for entry in entries
                    ],
                },
                status=STATUS.HTTP_200_OK,
            )
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("%s failed: %s", self.log_label, e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class HRMPayrollConfigStatusView(HRMPayrollBaseView):
    """
    GET ``?company_reference_id=`` — can this company post payroll, and if not, why not.

    Returns ``{configured, missing[], unassigned_employees[], unassigned_employee_count,
    detail}``. HRM calls it to grey out its disburse button and warn during setup, which is
    the entire point: discovering that an account was never mapped, or that twelve people
    have no cost center, at the moment of paying 400 of them is the worst possible time.

    Same implementation the ERP config screen reads, so the two cannot drift.
    """

    log_label = 'hrm-payroll config-status'

    def get(self, request):
        try:
            company = _get_company(request.query_params)
            status_payload = build_config_status(company)
            return Response(
                {
                    'success': True,
                    'company_id': str(company.id),
                    'company_reference_id': company.reference_id,
                    **status_payload,
                },
                status=STATUS.HTTP_200_OK,
            )
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("%s failed: %s", self.log_label, e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


_RUN_VOUCHER_SOURCES = ('PAYROLL_ACCRUAL', 'PAYROLL_DISB', 'PAYROLL_CC_RECLASS')


def _parse_payroll_key(external_id):
    """
    ``(source_type, run_id, rest, released)`` from a payroll voucher's key.

    ``PAYROLL_DISB:300:ab12cd34ef56`` -> ('PAYROLL_DISB', '300', 'ab12cd34ef56', False). A
    released key carries ``:REVERSED:<uuid>`` or ``:CANCELLED:<uuid>`` on the end; a reclass
    key carries ``<record>:<change>`` where a disbursement carries its batch.
    """
    parts = (external_id or '').split(':')
    marks = [i for i, p in enumerate(parts) if p in ('REVERSED', 'CANCELLED')]
    if marks:
        parts = parts[:marks[0]]
    source_type = parts[0] if parts else ''
    run_id = parts[1] if len(parts) > 1 else ''
    return source_type, run_id, ':'.join(parts[2:]), bool(marks)


class HRMPayrollRunVouchersView(HRMPayrollBaseView):
    """
    GET ``?company_reference_id=&hrm_object_id=<payroll run id>`` - every voucher ERP holds
    for one payroll run: the accrual, each disbursement batch and each cost-centre reclass,
    live or not, keys released or not.

    ``voucher-status`` answers "where does this voucher I know about stand". This answers the
    other half of a reconciliation - "what do you have that I might not know about" - which
    is how HRM finds a voucher posted for one of its runs by some other HRM database, or a
    batch whose reference row it never managed to write.
    """

    log_label = 'hrm-payroll run-vouchers'

    def get(self, request):
        try:
            company = _get_company(request.query_params)
            run_id = str(request.query_params.get('hrm_object_id') or '').strip()
            if not run_id.isdigit():
                raise DjangoValidationError("'hrm_object_id' (the payroll run id) is required.")
            pattern = r"^(%s):%s(:|$)" % ('|'.join(_RUN_VOUCHER_SOURCES), run_id)
            entries = (JournalEntry.objects
                       .filter(company=company, external_id__regex=pattern)
                       .order_by('created_at'))
            vouchers = []
            for entry in entries:
                source_type, _, rest, released = _parse_payroll_key(entry.external_id)
                vouchers.append({
                    'journal_entry_id': str(entry.pk),
                    'voucher_no': entry.doc_no or '',
                    'status': entry.status,
                    'voucher_date': entry.date.isoformat() if entry.date else None,
                    'amount': str(entry_debit_total(entry)),
                    'external_id': entry.external_id,
                    'source_type': source_type,
                    'batch_seq': rest if source_type == 'PAYROLL_DISB' else '',
                    'reclass_key': rest if source_type == 'PAYROLL_CC_RECLASS' else '',
                    'key_released': released,
                })
            return Response({'success': True, 'company_reference_id': company.reference_id,
                             'payroll_run_id': run_id, 'vouchers': vouchers},
                            status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("%s failed: %s", self.log_label, e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class HRMPayrollCostCenterCoverageView(HRMPayrollBaseView):
    """
    POST ``{company_reference_id, employees: [{employee_id, payroll_location_id}]}`` - which
    of *these* employees have no cost centre to charge.

    The company-wide check (config-status, the unassigned-employees screen) looks at active
    employees and their current location. A payroll run is posted for its own employees -
    leavers included - at the location frozen on each record. This resolves exactly that
    population the way the accrual will (``get_employees_by_id`` with no status filter,
    then ``pin_payroll_locations``), so HRM can refuse to send a run for approval that the
    accrual would refuse later. An employee ERP has never received is reported too.
    """

    log_label = 'hrm-payroll cost-center-coverage'

    def post(self, request):
        try:
            company = _get_company(request.data)
            rows = [row for row in (request.data.get('employees') or [])
                    if str(row.get('employee_id') or '').strip()]
            employee_ids = [str(row['employee_id']) for row in rows]
            # get_employees_by_id refuses the whole list over one unknown id; here an
            # unknown id is an answer ("never synced"), so only the known ones go through it.
            synced = set(EmployeeModelSnapshot.objects.filter(
                company_reference_id=company.reference_id, employee_id__in=employee_ids,
            ).values_list('employee_id', flat=True))
            employees = get_employees_by_id(company, [i for i in employee_ids if i in synced])
            pin_payroll_locations(employees, rows)
            unassigned = find_unassigned_employees(
                company, get_payroll_config(company), employees.values())
            for employee_id in employee_ids:
                if employee_id not in employees:
                    unassigned.append({
                        'employee_id': employee_id, 'employee_name': '',
                        'working_location_id': None, 'working_location_name': None,
                        'reason': 'EMPLOYEE_NOT_SYNCED',
                        'reason_label': 'Not in ERP',
                        'reason_display': ('ERP has never received this employee from HRM. '
                                           'Re-save the employee in HRM so it syncs.'),
                    })
            return Response({'success': True, 'checked': len(employee_ids),
                             'unassigned_employees': unassigned,
                             'unassigned_employee_count': len(unassigned)},
                            status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("%s failed: %s", self.log_label, e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
