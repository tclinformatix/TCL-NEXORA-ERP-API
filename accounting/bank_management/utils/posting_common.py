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
                     lines, source_obj=None, external_tag=None, cost_center=None):
    """
    Build + post + finalize a balanced journal entry from a list of line dicts:
      {account, debit?, credit?, subsidiary_entity?, cost_center?, description?}
    Returns the POSTED JournalEntry. Shared by treasury/loan/LC/BG/FX modules.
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
    entry = JournalEntry.objects.create(
        company=company, journal=journal, date=d, period=period, currency=currency,
        narration=narration, reference=reference or "", status='SUBMITTED', **kwargs)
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
