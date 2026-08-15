"""
Reverse a payroll, loan or advance voucher.

Called when HRM undoes something that had already been posted — a payroll run cancelled
after approval, a payment un-marked, a loan disbursement voided.

Reversal is never a delete. ``PostingEngine.reverse_entry`` posts a mirror voucher with
debits and credits swapped, carrying the subsidiary tags and cost centers across so the
employee sub-ledger nets back to zero rather than being left with a dangling tagged balance,
and flips the original to REVERSED. Both vouchers stay in the ledger, which is what an audit
trail means.

The one exception is an entry still SUBMITTED or DRAFT: ``reverse_entry`` requires a POSTED
original, and an unposted entry has not hit the GL, so it is unlinked and deleted instead.
That is the same branch ``grn_approval_service`` takes.
"""

import logging

from django.core.exceptions import ValidationError
from django.utils import timezone

from accounting.bank_management.utils.posting_common import to_date
from accounting.journal.posting_engine import PostingEngine

from accounting.payroll_accounting.utils.posting_support import (
    SOURCE_EMP_ADV_DISB,
    SOURCE_EMP_LOAN_DISB,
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
}


def reverse_payroll_voucher(*, company, source_type, hrm_object_id, reversal_date=None,
                            reason=None, batch_seq=None, release_key=False):
    """
    Reverse the voucher posted under ``(source_type, hrm_object_id)``.

    ``batch_seq`` is required for PAYROLL_DISB, whose key includes it — a run paid in two
    batches has two vouchers, and "reverse the disbursement for run X" is ambiguous without
    saying which batch.

    ``release_key`` renames the original's ``external_id`` after reversal so the same source
    object can be posted again — the corrected-and-re-approved case. Left off by default,
    because the common case (a cancellation) should keep the key occupied so a stray retry
    finds the reversed voucher instead of silently posting a fresh one.

    Returns ``(reversal_entry_or_None, original_entry, outcome)`` where outcome is one of
    ``'REVERSED'``, ``'DELETED'`` or ``'ALREADY_REVERSED'``.
    """
    if source_type not in SOURCE_TYPES:
        raise ValidationError(
            f"Unknown voucher source type {source_type!r}. "
            f"Expected one of: {', '.join(sorted(SOURCE_TYPES))}."
        )
    if not hrm_object_id:
        raise ValidationError("hrm_object_id is required to reverse a voucher.")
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
            f"No voucher was posted for {source_type} {hrm_object_id}, so there is nothing "
            "to reverse."
        )
    if entry.company_id != company.id:
        # Scoping check: an id from one company must never reverse another's voucher.
        raise ValidationError(
            f"Voucher {entry.doc_no} does not belong to this company."
        )

    if entry.status == 'REVERSED':
        # Idempotent, for the same reason posting is: HRM may retry after a timeout.
        existing_reversal = entry.reversals.order_by('-created_at').first()
        return existing_reversal, entry, 'ALREADY_REVERSED'

    if entry.status in ('DRAFT', 'SUBMITTED'):
        # Never reached the GL. reverse_entry would refuse it, and a mirror of an unposted
        # voucher would be noise in the ledger.
        logger.info(
            "Deleting unposted payroll voucher %s (%s) for %s %s",
            entry.doc_no, entry.status, source_type, hrm_object_id,
        )
        entry.external_id = None
        entry.save(update_fields=['external_id'])
        entry.lines.all().delete()
        entry.delete()
        return None, None, 'DELETED'

    if entry.status != 'POSTED':
        raise ValidationError(
            f"Voucher {entry.doc_no} is {entry.status} and cannot be reversed."
        )

    reversal = PostingEngine().reverse_entry(
        entry,
        to_date(reversal_date) or timezone.localdate(),
        reason or f"Reversal of {source_type} {hrm_object_id}",
    )

    if release_key:
        # Free the idempotency key so a corrected version of the same source object can be
        # posted. The original key is kept inside the new value so the audit trail still
        # reads back to the HRM object.
        entry.external_id = f"{external_id}:REVERSED:{entry.pk}"[:120]
        entry.save(update_fields=['external_id'])

    return reversal, entry, 'REVERSED'
