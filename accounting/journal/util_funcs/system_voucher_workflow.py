"""
Vouchers raised by procurement and inventory documents follow the same maker-checker flow as a
hand-keyed voucher: they are created SUBMITTED, validated, and routed to the company's voucher
signatory chain. A person verifies and posts them; nothing posts itself.

    GRN / general receipt / vendor bill / debit note / material issue / stock transfer /
    stock adjustment / opening stock
        → submit_system_voucher()        SUBMITTED + JournalEntrySubmittedBy + approvals
        → last signatory approves        JournalEntryUtils.post_approval_logic → POSTED
          (no chain configured)          "Post" from Accounting → post_journal_entry → POSTED

The stock movement still happens when the document is approved: stock is a physical fact, the
voucher is Finance's statement about it. Until the voucher posts, the inventory ↔ GL
reconciliation reports the difference in its UNPOSTED_VOUCHER bucket (a timing difference).

Reversing a document calls reverse_or_void_voucher():
    POSTED voucher   → a mirror entry is created SUBMITTED and routed exactly like the original;
                       when it posts, the original becomes REVERSED (JournalEntryUtils.
                       post_approval_logic). Until then the original stays POSTED.
    unposted voucher → taken out of the approval queue and ARCHIVED, so it can never post for a
                       document that no longer stands.
"""
import logging

from django.core.exceptions import ValidationError

logger = logging.getLogger(__name__)

UNPOSTED_STATUSES = ('DRAFT', 'SUBMITTED', 'RESUBMITTED')

# Documents whose voucher amounts must equal their stock movement. A rejected voucher of one
# of these returns to DRAFT so Finance can correct an account or cost center — never an amount.
SYSTEM_SOURCES = (
    'GRN', 'VENDOR_BILL', 'DEBIT_NOTE', 'MATERIAL_ISSUE', 'STOCK_TRANSFER',
    'STOCK_ADJUSTMENT', 'OPENING_STOCK',
    # Construction billing and WIP relief (routed like the rest since 2026-10)
    'IPC', 'RA_BILL', 'REVENUE_RECOGNITION', 'WIP_RELIEF',
    # Sales (order-to-cash) and revenue
    'SALES_DELIVERY', 'SALES_INVOICE', 'SALES_CREDIT_NOTE', 'SALES_DEBIT_NOTE', 'SALES_RETURN',
    'AR_WRITE_OFF', 'AR_SETTLEMENT', 'DEFERRED_REVENUE', 'REVENUE_ACCRUAL',
    # Production
    'PRODUCTION_ISSUE', 'PRODUCTION_ABSORPTION', 'PRODUCTION_RECEIPT', 'PRODUCTION_VARIANCE',
    'OVERHEAD_TRUE_UP',
)


def document_employee(document):
    """The person the voucher is attributed to: whoever approved the document, else its author."""
    for attr in ('approved_by', 'last_updated_by', 'created_by', 'received_by'):
        employee = getattr(document, attr, None)
        if employee is not None and getattr(employee, 'employee_id', None):
            return employee
    return None


def submit_system_voucher(entry, document=None, employee=None):
    """
    Validate a freshly built SUBMITTED voucher and put it in the approval queue.

    Validation (period open, balanced, COA context, sub-ledger tags) raises — a voucher that
    cannot post must stop the document's approval, exactly as before. Routing never raises: an
    unrouted but valid voucher is visible in Accounting and can be posted there.

    Returns the routing result ``{'routed', 'reason', 'layers'}``.
    """
    from accounting.journal.posting_engine import PostingEngine
    from accounting.payroll_accounting.utils.voucher_approval import route_for_approval

    if entry.status != 'SUBMITTED':
        raise ValidationError(f'System voucher must be SUBMITTED to be routed (is {entry.status}).')
    PostingEngine().post_entry(entry, create=True)

    employee = employee or (document_employee(document) if document is not None else None)
    result = route_for_approval(
        entry, entry.company,
        submitted_by_employee_id=getattr(employee, 'employee_id', None),
        submitted_by_name=getattr(employee, 'employee_full_name', '') or '',
    )
    logger.info('System voucher %s (%s) submitted: %s', entry.doc_no, entry.system_source,
                result.get('reason'))
    return result


def pending_reversal(entry):
    """The reversing entry of ``entry`` that is still awaiting verification, if any."""
    from accounting.models import JournalEntry
    return JournalEntry.objects.filter(reversal_of=entry, status__in=UNPOSTED_STATUSES).first()


def _reversal_external_id(original):
    from accounting.models import JournalEntry
    source = original.external_id or str(original.pk)
    if ':' in source:
        source = source.rsplit(':', 1)[1]
    base = f'REV:{source.split("#", 1)[0]}'
    attempt = JournalEntry.objects.filter(reversal_of=original).count() + 1
    candidate = base if attempt == 1 else f'{base}#{attempt}'
    while JournalEntry.objects.filter(external_id=candidate).exists():
        attempt += 1
        candidate = f'{base}#{attempt}'
    return candidate


def submit_reversal(original, reversal_date, reason, employee=None):
    """
    Mirror a POSTED system voucher into a SUBMITTED reversing entry and route it for approval.
    The original stays POSTED until the reversal itself posts.
    """
    from django.contrib.contenttypes.models import ContentType
    from django.db import transaction
    from accounting.models import FiscalPeriod, JournalEntry, JournalLine, JournalSequence

    if original.status != 'POSTED':
        raise ValidationError(f'Only a posted voucher can be reversed ({original.doc_no} is {original.status}).')
    if not reversal_date:
        raise ValidationError('Reversal date is required.')
    existing = pending_reversal(original)
    if existing is not None:
        raise ValidationError(
            f'Voucher {original.doc_no} already has a reversal awaiting posting ({existing.doc_no}).'
        )
    period = FiscalPeriod.objects.filter(
        fiscal_year__company=original.company, start_date__lte=reversal_date,
        end_date__gte=reversal_date, status='OPEN',
    ).first()
    if not period:
        raise ValidationError('No OPEN fiscal period found for the reversal date.')

    with transaction.atomic():
        reversal = JournalEntry.objects.create(
            company=original.company, journal=original.journal, date=reversal_date, period=period,
            currency=original.currency, reference=f'Reversal of {original.doc_no}',
            narration=reason or original.narration, status='SUBMITTED', reversal_of=original,
            coa_entity_type=original.coa_entity_type, coa_entity_id=original.coa_entity_id,
            reference_id=original.reference_id,
            is_system_generated=True, system_source=original.system_source,
            external_model_content_type=original.external_model_content_type
            or ContentType.objects.get_for_model(original),
            # external_id is unique: tag it the way source_link_resolver._clean_pk understands
            # (REV:<source pk>, #n for a later attempt after an archived one).
            external_id=_reversal_external_id(original),
        )
        reversal.doc_no = JournalSequence.next_doc_no(original.journal, reversal.date)
        reversal.save(update_fields=['doc_no'])
        JournalLine.objects.bulk_create([
            JournalLine(
                entry=reversal, line_no=i, account=line.account, cost_center=line.cost_center,
                description=f'Reversal: {line.description or ""}', debit=line.credit, credit=line.debit,
                subsidiary_entity=line.subsidiary_entity,
                subsidiary_entity_type=line.subsidiary_entity_type,
                subsidiary_code=line.subsidiary_code, subsidiary_name=line.subsidiary_name,
            )
            for i, line in enumerate(original.lines.order_by('line_no'), start=1)
        ])
        submit_system_voucher(reversal, employee=employee)
    return reversal


def reverse_or_void_voucher(entry, reversal_date, reason, employee=None):
    """
    Undo a document's voucher. Returns ``('REVERSAL_SUBMITTED', reversing_entry)`` for a posted
    voucher, ``('ARCHIVED', None)`` for an unposted one, ``(status, None)`` when there is nothing
    to do (already reversed / archived).
    """
    from accounting.payroll_accounting.utils.voucher_approval import withdraw_approvals

    if entry is None:
        return None, None
    if entry.status == 'POSTED':
        return 'REVERSAL_SUBMITTED', submit_reversal(entry, reversal_date, reason, employee=employee)
    if entry.status in UNPOSTED_STATUSES:
        withdraw_approvals(entry, reason=reason)
        entry.status = 'ARCHIVED'
        entry.narration = f'{entry.narration or ""}\n[Archived unposted] {reason}'.strip()
        entry.save(update_fields=['status', 'narration'])
        logger.info('Unposted system voucher %s archived: %s', entry.doc_no, reason)
        return 'ARCHIVED', None
    return entry.status, None


def is_locked_system_voucher(entry):
    """True for a procurement / inventory voucher whose amounts must not be edited by hand."""
    return bool(getattr(entry, 'is_system_generated', False)) and \
        (getattr(entry, 'system_source', '') or '') in SYSTEM_SOURCES
