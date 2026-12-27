"""
Reverse a payroll, loan or advance voucher.

Called when HRM undoes something that had already been posted — a payroll run cancelled
after approval, a payment un-marked, a loan disbursement voided.

Reversal is never a delete. ``PostingEngine.reverse_entry`` posts a mirror voucher with
debits and credits swapped, carrying the subsidiary tags and cost centers across so the
employee sub-ledger nets back to zero rather than being left with a dangling tagged balance,
and flips the original to REVERSED. Both vouchers stay in the ledger, which is what an audit
trail means.

The one exception is an entry still SUBMITTED or DRAFT. ``reverse_entry`` requires a POSTED
original, and an unposted entry never hit the GL, so there is no mirror worth posting — it is
**archived** instead: status ARCHIVED, idempotency key released, lines left intact.

Archived rather than deleted, which is what this used to do. Payroll vouchers are now raised
SUBMITTED and posted by hand (see ``posting_common``), so "cancel something that was never
posted" went from a rare edge case to the ordinary path — and deleting the ordinary path
means a payroll run can be approved, produce a voucher, be cancelled, and leave ERP with no
record that any of it happened. ARCHIVED is outside ``accounting.constants.BALANCE_STATUSES``,
so it is exactly as balance-neutral as deletion was, while still being readable afterwards.
"""

import logging

from django.core.exceptions import ValidationError
from django.utils import timezone

from accounting.bank_management.utils.posting_common import to_date
from accounting.journal.posting_engine import PostingEngine
from accounting.models import JournalEntry

from accounting.payroll_accounting.utils.payment_mechanism import unwind_linked_documents
from accounting.payroll_accounting.utils.voucher_approval import withdraw_approvals
from accounting.payroll_accounting.utils.posting_support import (
    SOURCE_EMP_ADV_DISB,
    SOURCE_EMP_ADV_OPENING,
    SOURCE_EMP_LOAN_DISB,
    SOURCE_EMP_LOAN_OPENING,
    SOURCE_EMP_LOAN_SETTLE,
    SOURCE_PAYROLL_ACCRUAL,
    SOURCE_PAYROLL_DISB,
    build_external_id,
    find_existing_entry,
)

logger = logging.getLogger(__name__)


# HRM names a source type and its own object id; ERP rebuilds the idempotency key from them
# rather than having HRM send a raw external_id, so the key format stays owned by one side.
SOURCE_TYPES = {
    SOURCE_PAYROLL_ACCRUAL,
    SOURCE_PAYROLL_DISB,
    SOURCE_EMP_LOAN_DISB,
    SOURCE_EMP_ADV_DISB,
    # A payment that bounced or was entered against the wrong loan.
    SOURCE_EMP_LOAN_SETTLE,
    # A backfill posted against the wrong contra account, or for a balance that turned out
    # to be wrong, has to be undoable like anything else. Reversing one simply takes the
    # brought-forward receivable back off, which is what it should do.
    SOURCE_EMP_LOAN_OPENING,
    SOURCE_EMP_ADV_OPENING,
}


def _cancellation_narration(entry, reason, source_type, hrm_object_id):
    """
    Stamp why an unposted voucher was cancelled onto the voucher itself.

    An ARCHIVED entry has no mirror to carry the explanation, and the HRM record that
    prompted it may no longer exist by the time someone reads this. The original narration
    is kept in front, because what the voucher *was* is still the first thing worth knowing.
    """
    note = (reason or f"cancelled by HRM ({source_type} {hrm_object_id})").strip()
    original = (entry.narration or '').strip()
    stamped = f"[CANCELLED — {note}]"
    return f"{original} {stamped}".strip()[:2000] if original else stamped[:2000]


#: A voucher in one of these is off the books for good; anything else still stands.
_FINISHED_STATUSES = ('REVERSED', 'ARCHIVED')


def live_disbursements_for_accrual(entry):
    """
    The disbursement vouchers still standing for the run this accrual belongs to.

    Empty for anything that is not a payroll accrual. The accrual's key is
    ``PAYROLL_ACCRUAL:<run>`` (plus a ``:REVERSED:``/``:CANCELLED:`` suffix once released),
    and every batch paid against that run is keyed ``PAYROLL_DISB:<run>:<batch>``.
    """
    external_id = entry.external_id or ''
    prefix = f'{SOURCE_PAYROLL_ACCRUAL}:'
    if not external_id.startswith(prefix):
        return JournalEntry.objects.none()
    run_id = external_id[len(prefix):].split(':', 1)[0]
    if not run_id:
        return JournalEntry.objects.none()
    return (JournalEntry.objects
            .filter(company_id=entry.company_id,
                    external_id__startswith=f'{SOURCE_PAYROLL_DISB}:{run_id}:')
            .exclude(status__in=_FINISHED_STATUSES)
            .order_by('date', 'doc_no'))


def assert_accrual_reversible(entry):
    """
    Refuse to take a payroll accrual off the books while money paid against it stands.

    Reversing the accrual alone leaves "paid but never accrued": the disbursements debit
    Salary Payable for salaries the ledger no longer says were owed, and the control account
    goes negative. That is the state true_test's run 300 was found in. The disbursements come
    off first (HRM's run reversal already does it in that order), then the accrual.
    """
    standing = list(live_disbursements_for_accrual(entry)[:20])
    if standing:
        listed = ', '.join(f'{e.doc_no or e.pk} ({e.status})' for e in standing)
        raise ValidationError(
            f"Voucher {entry.doc_no} is a payroll accrual and {len(standing)} disbursement "
            f"voucher(s) paid against it still stand: {listed}. Reverse or cancel those "
            "first - otherwise the ledger shows salary paid that was never accrued."
        )


def reverse_payroll_voucher(*, company, source_type=None, hrm_object_id=None,
                            reversal_date=None, reason=None, batch_seq=None,
                            release_key=False, journal_entry_id=None):
    """
    Reverse the voucher posted under ``(source_type, hrm_object_id)``, or the one named
    directly by ``journal_entry_id``.

    ``batch_seq`` is required for PAYROLL_DISB, whose key includes it — a run paid in two
    batches has two vouchers, and "reverse the disbursement for run X" is ambiguous without
    saying which batch.

    **``journal_entry_id`` is how a consolidated voucher is reversed.** A batch voucher's key
    is a digest of its members, not any one member's id, so there is no ``(source_type,
    hrm_object_id)`` pair that names it — and reversing "the voucher for loan X" would be the
    wrong request anyway, since the voucher covers four hundred loans and comes off the
    ledger as a whole or not at all. HRM stores the journal entry id on every member's
    reference row and sends that instead.

    ``release_key`` renames the original's ``external_id`` after reversal so the same source
    object can be posted again — the corrected-and-re-approved case. Left off by default,
    because the common case (a cancellation) should keep the key occupied so a stray retry
    finds the reversed voucher instead of silently posting a fresh one.

    Returns ``(reversal_entry_or_None, original_entry, outcome)`` where outcome is one of:

    ``'REVERSED'``        the original was POSTED; a mirror voucher now offsets it;
    ``'CANCELLED'``       the original was never posted and is now ARCHIVED, key released;
    ``'ALREADY_REVERSED'`` a retry of something already undone — not an error.
    """
    if journal_entry_id:
        entry = (
            JournalEntry.objects
            .select_related('journal', 'company', 'currency')
            .filter(pk=journal_entry_id)
            .first()
        )
        if not entry:
            raise ValidationError(
                f"No voucher {journal_entry_id} exists, so there is nothing to reverse."
            )
        # The key is still needed for the release/rename below, and it is the voucher's own
        # rather than one rebuilt from a source object — which is the point of this branch.
        external_id = entry.external_id or ''
        source_type = source_type or entry.system_source or ''
        hrm_object_id = hrm_object_id or entry.doc_no
    else:
        if source_type not in SOURCE_TYPES:
            raise ValidationError(
                f"Unknown voucher source type {source_type!r}. "
                f"Expected one of: {', '.join(sorted(SOURCE_TYPES))}."
            )
        if not hrm_object_id:
            raise ValidationError(
                "hrm_object_id (or journal_entry_id) is required to reverse a voucher."
            )
        if source_type == SOURCE_PAYROLL_DISB and batch_seq in (None, ''):
            raise ValidationError(
                "batch_seq is required to reverse a payroll disbursement — a run paid in "
                "several batches has one voucher per batch."
            )

        parts = [hrm_object_id] if batch_seq in (None, '') else [hrm_object_id, batch_seq]
        external_id = build_external_id(source_type, *parts)
        entry = find_existing_entry(external_id)
        if not entry:
            raise ValidationError(
                f"No voucher was posted for {source_type} {hrm_object_id}, so there is "
                "nothing to reverse."
            )
    if entry.company_id != company.id:
        # Scoping check: an id from one company must never reverse another's voucher.
        raise ValidationError(
            f"Voucher {entry.doc_no} does not belong to this company."
        )

    if entry.status not in _FINISHED_STATUSES:
        assert_accrual_reversible(entry)

    if entry.status == 'REVERSED':
        # Idempotent, for the same reason posting is: HRM may retry after a timeout.
        existing_reversal = entry.reversals.order_by('-created_at').first()
        return existing_reversal, entry, 'ALREADY_REVERSED'

    if entry.status == 'ARCHIVED':
        # Already cancelled on an earlier attempt. Same idempotency argument: a retry that
        # finds the work done should confirm it, not refuse.
        return None, entry, 'ALREADY_REVERSED'

    if entry.status in ('DRAFT', 'SUBMITTED', 'RESUBMITTED'):
        # Never reached the GL. reverse_entry would refuse it, and a mirror of an unposted
        # voucher would be noise in the ledger — so archive it and free the key.
        logger.info(
            "Archiving unposted payroll voucher %s (%s) for %s %s",
            entry.doc_no, entry.status, source_type, hrm_object_id,
        )
        unwound = unwind_linked_documents(entry, reason=reason or 'Payroll cancelled')
        # Take it out of every approver's queue. Left behind, approving it later would post
        # a voucher for a payroll run that no longer exists.
        withdraw_approvals(entry, reason=reason or 'Payroll cancelled')
        entry.status = 'ARCHIVED'
        entry.narration = _cancellation_narration(entry, reason, source_type, hrm_object_id)
        # Always released, unlike the POSTED path's opt-in `release_key`. A voucher that
        # never hit the GL leaves nothing behind for a stray retry to find, so holding its
        # key would only block the corrected run that is about to be posted.
        fields = ['status', 'narration']
        if external_id:
            entry.external_id = f"{external_id}:CANCELLED:{entry.pk}"[:120]
            fields.append('external_id')
        entry.save(update_fields=fields)
        entry._payroll_unwound = unwound
        return None, entry, 'CANCELLED'

    if entry.status != 'POSTED':
        raise ValidationError(
            f"Voucher {entry.doc_no} is {entry.status} and cannot be reversed."
        )

    # Before the mirror, not after: a cheque that is still ISSUED against a voucher being
    # reversed is money someone can still walk into a bank with, and the reversal is not
    # finished until it has been stopped.
    unwound = unwind_linked_documents(entry, reason=reason or 'Payroll reversed')

    reversal = PostingEngine().reverse_entry(
        entry,
        to_date(reversal_date) or timezone.localdate(),
        reason or f"Reversal of {source_type} {hrm_object_id}",
    )
    reversal._payroll_unwound = unwound

    # Free the idempotency key so a corrected version of the same source object can be
    # posted. The original key is kept inside the new value so the audit trail still reads
    # back to the HRM object. Nothing to free when the voucher never carried a key.
    if release_key and external_id:
        entry.external_id = f"{external_id}:REVERSED:{entry.pk}"[:120]
        entry.save(update_fields=['external_id'])

    return reversal, entry, 'REVERSED'
