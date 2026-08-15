"""
Service-authenticated endpoints HRM calls to put payroll money into the general ledger.

Five writes — salary accrual, salary disbursement, loan disbursement, advance disbursement,
and the reversal of any of them — plus two reads HRM uses to preflight: the bank accounts it
may pay from, and whether this company is configured to post at all.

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
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from snapshot.models import CompanyModelSnapShot
from system_manager.error_flattener import flatten_error

from accounting.bank_management.models import BankAccount, BankAccountStatus
from accounting.payroll_accounting.models import PayrollAccountingConfig
from accounting.payroll_accounting.utils.config_resolver import build_config_status
from accounting.payroll_accounting.utils.employee_advance_posting_service import (
    post_employee_advance_disbursement,
)
from accounting.payroll_accounting.utils.employee_loan_posting_service import (
    post_employee_loan_disbursement,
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

from .authentication import ServiceAuthentication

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
    """
    return {
        'voucher_no': entry.doc_no,
        'journal_entry_id': str(entry.pk),
        'status': entry.status,
        'voucher_date': entry.date.isoformat() if entry.date else None,
        'posted_at': entry.created_at.isoformat() if entry.created_at else None,
        'amount': str(amount),
        'external_id': entry.external_id,
    }


@method_decorator(csrf_exempt, name='dispatch')
class HRMPayrollBaseView(APIView):
    authentication_classes = [ServiceAuthentication]
    # HMAC service auth is the security control here — the project default IsAuthenticated
    # would 403 a service call, which has no ERP user session. Same as WebhookReceiverView.
    permission_classes = [AllowAny]

    # Named by the subclass so failures are greppable to one endpoint.
    log_label = 'hrm-payroll'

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


class HRMPayrollPostDisbursementView(HRMPayrollBaseView):
    """
    POST — settle the accrued liability and take the money out of the bank.

    Body adds ``batch_seq``, ``payment_date`` and an optional ``erp_bank_account_id`` to the
    accrual's identifiers, with ``employees[]`` carrying net pay and payment method.

    ``batch_seq`` is what makes partial payment work: each ``mark_as_paid`` call is its own
    voucher, and re-sending the same batch returns the first one instead of paying twice.
    HRM calls this synchronously and blocks on it — if it fails, the run is not marked paid.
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


class HRMPayrollReverseVoucherView(HRMPayrollBaseView):
    """
    POST ``{company_reference_id, source_type, hrm_object_id, batch_seq?, reversal_date?,
    reason?, release_key?}`` — undo a posted voucher.

    ``source_type`` is one of PAYROLL_ACCRUAL, PAYROLL_DISB, EMP_LOAN_DISB, EMP_ADV_DISB;
    ERP rebuilds the idempotency key from it and HRM's own object id, so the key format
    stays owned by one side. ``batch_seq`` is required for PAYROLL_DISB, whose vouchers are
    per payment batch.

    Reversal posts a mirror voucher rather than deleting anything, so both stay in the
    ledger. The outcome says which of three things happened:

      ``REVERSED``          — mirror posted, original flipped to REVERSED
      ``DELETED``           — the voucher had never reached the GL, so it was removed
      ``ALREADY_REVERSED``  — nothing to do; the retry-safe answer, not an error

    ``release_key`` frees the idempotency key so a corrected version of the same HRM object
    can be posted again. Off by default: after a plain cancellation the key should stay
    occupied, so a stray retry finds the reversed voucher instead of posting a fresh one.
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
                    reversal_date=data.get('reversal_date'),
                    reason=data.get('reason'),
                    release_key=bool(data.get('release_key', False)),
                )
            return Response(
                {
                    'success': True,
                    'outcome': outcome,
                    # None when the voucher was deleted rather than reversed — HRM should
                    # clear its reference row in that case, not store a mirror that
                    # does not exist.
                    'voucher_no': reversal.doc_no if reversal else None,
                    'journal_entry_id': str(reversal.pk) if reversal else None,
                    'reversed_entry_id': str(original.pk) if original else None,
                    'reversed_voucher_no': original.doc_no if original else None,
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
    """

    log_label = 'hrm-payroll bank-accounts'

    def get(self, request):
        try:
            company = _get_company(request.query_params)
            config = PayrollAccountingConfig.objects.filter(company=company).first()
            default_id = config.default_payroll_bank_account_id if config else None

            accounts = (
                BankAccount.objects
                .select_related('bank', 'currency', 'tagged_ledger_account')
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
                            'branch_name': account.branch_name,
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
