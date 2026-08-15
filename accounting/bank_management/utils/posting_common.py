"""Shared posting finalization for the bank/treasury suite.

PostingEngine.post_entry(create=True) validates + assigns a doc_no but leaves the
entry SUBMITTED (its POSTED transition is gated by the generic signatory flow).
Bank/treasury documents carry their OWN lifecycle (BankTransaction / Payment /
Receipt / Cheque states are the maker-checker), so once we post their journal we
finalize the entry to POSTED — this is what makes it hit the derived GL balance and
what makes reversal (which requires a POSTED original) work.
"""


def finalize_posted(entry):
    if entry.status != 'POSTED':
        entry.status = 'POSTED'
        entry.save(update_fields=['status'])
    return entry


def to_date(value):
    """Coerce ISO strings / datetimes to a date (source docs may hold the raw
    request string in memory before a DB round-trip)."""
    from datetime import date, datetime
    if value is None or isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()


def post_entry_lines(*, company, journal, date, currency, narration, reference,
                     lines, source_obj=None, external_tag=None, cost_center=None,
                     external_id=None, external_object_display=None,
                     is_system_generated=False, system_source=None):
    """
    Build + post + finalize a balanced journal entry from a list of line dicts:
      {account, debit?, credit?, subsidiary_entity?, cost_center?, description?}
    Returns the POSTED JournalEntry. Shared by treasury/loan/LC/BG/FX modules.

    ``external_id`` may be passed directly instead of via source_obj/external_tag, for
    sources that live in another service and so have no ERP row to point a content type
    at (payroll runs, loan disbursements). It is globally unique, which is what makes it
    the idempotency key: a caller checks for an existing entry before posting, and a
    concurrent double-post fails on the constraint rather than duplicating a voucher.
    ``is_system_generated`` / ``system_source`` mark the voucher as machine-created so
    the UI can distinguish it from a hand-keyed entry.
    """
    from decimal import Decimal
    from django.contrib.contenttypes.models import ContentType
    from accounting.models import JournalEntry, JournalLine, FiscalPeriod
    from accounting.journal.posting_engine import PostingEngine

    d = to_date(date)
    period = FiscalPeriod.find_for_date(company=company, on_date=d, require_open=True)
    kwargs = {}
    if source_obj is not None and external_tag:
        kwargs['external_model_content_type'] = ContentType.objects.get_for_model(source_obj.__class__)
        kwargs['external_id'] = f"{external_tag}:{source_obj.pk}"
    elif external_id:
        kwargs['external_id'] = external_id
    if external_object_display:
        kwargs['external_object_display'] = external_object_display
    entry = JournalEntry.objects.create(
        company=company, journal=journal, date=d, period=period, currency=currency,
        narration=narration, reference=reference or "", status='SUBMITTED',
        is_system_generated=is_system_generated, system_source=system_source or '',
        **kwargs)
    objs = []
    for i, ld in enumerate(lines, start=1):
        line = JournalLine(
            entry=entry, line_no=i, account=ld['account'],
            cost_center=ld.get('cost_center') or cost_center,
            description=ld.get('description', narration),
            debit=ld.get('debit', Decimal('0')), credit=ld.get('credit', Decimal('0')))
        sub = ld.get('subsidiary_entity')
        if sub:
            line.subsidiary_entity = sub
            line.subsidiary_entity_type = sub.entity_type
            line.subsidiary_code = sub.code or ""
            line.subsidiary_name = sub.display_name or ""
        objs.append(line)
    JournalLine.objects.bulk_create(objs)
    PostingEngine().post_entry(entry, create=True)
    finalize_posted(entry)
    return entry
