"""Advance each journal's monthly sequence past vouchers already imported."""
from django.db import transaction


def seed_journal_sequences(config, *, dry_run=False, stdout=None):
    """Set each journal's current creation-month high-water mark."""
    from accounting.models import JournalEntry, JournalSequence

    write = stdout.write if stdout else print
    company = config.COMPANY

    # order_by() clears JournalEntry's default ordering (-date, -doc_no): Django
    # adds ordering columns to DISTINCT, which turned 11 journals into 9,116
    # loop iterations and kept wave 6 seeding for hours over the remote link.
    journal_ids = list(
        JournalEntry.objects.filter(company=company)
        .order_by().values_list('journal_id', flat=True).distinct()
    )
    if dry_run:
        return {'journal_sequences_seeded': len(journal_ids)}

    seeded = 0
    period_key = JournalSequence.period_key()
    for journal_id in journal_ids:
        with transaction.atomic():
            JournalSequence.objects.get_or_create(journal_id=journal_id)
            sequence = JournalSequence.objects.select_for_update().get(
                journal_id=journal_id
            )
            issued = JournalSequence.max_issued_number(sequence.journal, period_key)
            current = (sequence.current_no or 0) if (
                sequence.reset == 'NEVER' or sequence.last_reset_year == period_key
            ) else 0
            new_no = max(current, issued)
            if new_no == sequence.current_no and sequence.last_reset_year == period_key:
                continue
            sequence.current_no = new_no
            sequence.last_reset_year = period_key
            sequence.save(update_fields=['current_no', 'last_reset_year'])
            seeded += 1

    write(f"  advanced {seeded} journal sequence(s) past the migrated vouchers")
    return {'journal_sequences_seeded': seeded}
