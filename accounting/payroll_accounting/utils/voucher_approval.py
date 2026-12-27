"""
Put payroll vouchers into ERP's maker-checker queue instead of leaving them for someone to
find.

A payroll voucher is raised by another service, on the strength of an approval that happened
in HRM. It must not post itself — HRM's approvers signed off on a payroll, not on which GL
accounts it lands in, and nobody in Finance has yet looked at it. But leaving it SUBMITTED
and unclaimed is barely better: it sits outside ``accounting.constants.BALANCE_STATUSES``,
so the month shows no salary expense at all, and the only way anyone learns is by noticing
an absence.

So the voucher goes where every other ERP document goes when it needs a second pair of eyes:
``ERPSignatoryApproval``, the same chain a hand-keyed journal enters through
``JournalEntryUtils.submit_journal``. Approving the last layer calls
``JournalEntryUtils.post_approval_logic``, which flips it to POSTED — and payroll's own
cascade then posts the bank transactions and stamps the cheques behind it.

**No engine configured is not an error.** A company that has not set up a signatory chain for
vouchers still has to be able to run payroll; its vouchers simply rest at SUBMITTED for
someone to post by hand, which is exactly where they were before this module existed. The
caller is told which of the two happened so the HRM screen can say so rather than guess.

**A submitter row is written first, and has to be.** ``post_approval_logic`` reads
``JournalEntrySubmittedBy`` to decide who to notify, and dereferences it without checking —
so a payroll voucher with no submitter would crash the approval of its own last layer, at
the least recoverable possible moment. HRM sends the employee who approved the payroll, and
``JournalEntry.USER_TYPE_CHOICES`` already carries ``HRM_USER`` for exactly this.
"""

import logging

from django.contrib.contenttypes.models import ContentType

logger = logging.getLogger(__name__)

#: What ERP's signatory engine calls a journal entry.
JOURNAL_ENTRY_MODEL = 'journalentry'


def route_for_approval(entry, company, *, submitted_by_employee_id=None,
                       submitted_by_name=''):
    """
    Send one payroll voucher into the approval chain, if the company has one.

    Returns ``{'routed': bool, 'reason': str, 'layers': int}`` — ``routed`` False with a
    reason is a normal outcome, not a failure.

    Never raises. A voucher that is correct and balanced must not be rolled back because the
    approval plumbing had a bad day: the accounting is the part that has to be right, and an
    unrouted voucher is visible and fixable while a rolled-back payroll posting is neither.
    """
    from system_manager.signatory_layer.models import (
        ERPSignatoryApproval, ERPSignatoryEngine,
    )

    try:
        _record_submitter(entry, submitted_by_employee_id, submitted_by_name)

        content_type = ContentType.objects.get_for_model(entry)

        existing = ERPSignatoryApproval.objects.filter(
            task_content_type=content_type, task_object_id=str(entry.pk),
        ).exists()
        if existing:
            # An idempotent re-post reached an entry that is already in the queue.
            return {'routed': True, 'reason': 'Already awaiting approval.', 'layers': 0}

        engine = (
            ERPSignatoryEngine.objects
            .prefetch_related('layers__signatories')
            .filter(company=company, task_content_type=content_type,
                is_active=True, location__isnull=True)
            .first()
        )
        if not engine:
            return {
                'routed': False,
                'reason': (
                    'No voucher signatory chain is configured for this company, so the '
                    'voucher is waiting to be posted manually in Accounting.'
                ),
                'layers': 0,
            }

        # The model-level API rather than ERPSignatoryApprovalUtils: that one audit-logs
        # against a request user, and there is no ERP user behind a service call. Context is
        # empty because _prepare_context returns {} for journal entries.
        approvals = ERPSignatoryApproval.create_approvals_for_task(entry, engine, {})
        count = len(approvals or [])
        logger.info(
            "Payroll voucher %s routed for approval: %s layer(s)", entry.doc_no, count,
        )
        return {
            'routed': True,
            'reason': f'Awaiting approval — {count} signatory layer(s).',
            'layers': count,
        }
    except Exception as e:                                      # pragma: no cover - defensive
        logger.exception(
            "Could not route payroll voucher %s for approval", getattr(entry, 'pk', None),
        )
        return {
            'routed': False,
            'reason': (
                f'The voucher was raised but could not be sent for approval ({e}). '
                'It can still be posted manually in Accounting.'
            ),
            'layers': 0,
        }


def _record_submitter(entry, employee_id, display_name):
    """
    Write the ``JournalEntrySubmittedBy`` row ``post_approval_logic`` will dereference.

    Falls back to any employee snapshot the company has if HRM named nobody — not to be
    tidy, but because the alternative is that approving the final layer raises
    ``AttributeError`` on a None and the voucher never posts. A slightly wrong name on a
    notification is a far smaller problem than that.
    """
    from accounting.models import JournalEntrySubmittedBy
    from snapshot.models import EmployeeModelSnapshot

    if JournalEntrySubmittedBy.objects.filter(journal_entry=entry).exists():
        return

    employee = None
    if employee_id:
        employee = EmployeeModelSnapshot.objects.filter(
            employee_id=str(employee_id),
            company_reference_id=entry.company.reference_id,
        ).first()
    if employee is None:
        employee = EmployeeModelSnapshot.objects.filter(
            company_reference_id=entry.company.reference_id,
        ).order_by('employee_id').first()
    if employee is None:
        logger.warning(
            "No employee snapshot for company %s; payroll voucher %s has no submitter row "
            "and cannot be routed for approval.", entry.company_id, entry.pk,
        )
        return

    JournalEntrySubmittedBy.objects.create(
        journal_entry=entry,
        submitted_by_user_type='HRM_USER',
        submitted_by_user_content_type=ContentType.objects.get_for_model(
            EmployeeModelSnapshot),
        submitted_by_user_id=employee.employee_id,
        submitted_by_user_display_name=(
            display_name or employee.employee_full_name or employee.employee_id
        ),
    )


def withdraw_approvals(entry, *, reason=''):
    """
    Take a voucher back out of the queue when it is reversed or cancelled.

    Without this, cancelling a payroll leaves its voucher sitting in every approver's list,
    and approving it later would post a voucher for a payroll run that no longer exists.

    Only pending approvals are removed. One that has already been actioned is a record of
    something a person did, and deleting it would erase that.
    """
    from system_manager.signatory_layer.models import ERPSignatoryApproval

    try:
        content_type = ContentType.objects.get_for_model(entry)
        # ERPSignatoryApproval.APPROVAL_STATUS_CHOICES: Pending / Approved / Rejected /
        # Overridden. Only Pending is untouched by a person.
        pending = ERPSignatoryApproval.objects.filter(
            task_content_type=content_type, task_object_id=str(entry.pk),
            status='Pending',
        )
        removed = pending.count()
        pending.delete()
        if removed:
            logger.info(
                "Withdrew %s pending approval(s) for voucher %s (%s)",
                removed, entry.doc_no, reason or 'reversed',
            )
        return removed
    except Exception:                                           # pragma: no cover - defensive
        logger.exception("Could not withdraw approvals for voucher %s", entry.pk)
        return 0
