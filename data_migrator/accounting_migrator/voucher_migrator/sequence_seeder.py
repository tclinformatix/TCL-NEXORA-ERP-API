"""
Wave 6, step 2 — advance ``JournalSequence`` past the migrated vouchers.

The migrator writes ``JournalEntry`` rows with ``objects.create()`` rather than
through ``PostingEngine``, which is the only thing that ever draws a number. So
after wave 6 every sequence still reads ``current_no = 0`` — the value
``Journal.save()`` seeded it with — and the first voucher a user raises in Nexora
would be numbered ``000001`` as though the general ledger were empty.

Migrated entries keep their KGeCom ``VoucherNo`` (``CPV-2502-0001``), which is a
different shape from an issued number (``CPV-2026-000001``), so this is not about
avoiding a collision. It is about continuity: the count a user sees on their next
voucher should reflect the ledger that is actually there.

Derived entirely from the **target** database rather than from the source rows,
for two reasons. It is then correct on a re-run where every source row is skipped
as unchanged, and it counts entries a human created in Nexora alongside the
migrated ones instead of pretending they do not exist.

``current_no`` is only ever raised, never lowered — running this twice, or
running it after users have started issuing numbers, cannot hand back a number
that is already in use.
"""
from django.db import transaction


def seed_journal_sequences(config, *, dry_run=False, stdout=None):
    """Set each journal's sequence to the entry count in its latest fiscal year."""
    from accounting.models import FiscalYear, JournalEntry, JournalSequence

    write = stdout.write if stdout else print
    company = config.COMPANY

    if dry_run:
        journals = (JournalEntry.objects.filter(company=company)
                    .values_list('journal_id', flat=True).distinct())
        return {'journal_sequences_seeded': len(set(journals))}

    fiscal_years = list(
        FiscalYear.objects.filter(company=company).order_by('-start_date')
    )
    if not fiscal_years:
        write("  no fiscal years for the company — journal sequences left untouched")
        return {'journal_sequences_seeded': 0}

    journal_ids = list(
        JournalEntry.objects.filter(company=company)
        .values_list('journal_id', flat=True).distinct()
    )

    seeded = 0
    for journal_id in journal_ids:
        entries = JournalEntry.objects.filter(company=company, journal_id=journal_id)

        # The most recent fiscal year this journal actually posted in. Numbering
        # resets per fiscal year, so only that year's count is the running total;
        # an earlier year's count would restart the moment a date crosses 1 July.
        latest = entries.order_by('-date').values_list('date', flat=True).first()
        if latest is None:
            continue
        fiscal_year = next(
            (fy for fy in fiscal_years if fy.start_date <= latest <= fy.end_date), None
        )
        if fiscal_year is None:
            write(f"  journal {journal_id}: latest entry {latest} falls outside every "
                  f"fiscal year — sequence left untouched")
            continue

        count = entries.filter(
            date__range=(fiscal_year.start_date, fiscal_year.end_date)
        ).count()
        label = FiscalYear.label_for(company, fiscal_year.end_date)

        with transaction.atomic():
            JournalSequence.objects.get_or_create(journal_id=journal_id)
            sequence = JournalSequence.objects.select_for_update().get(
                journal_id=journal_id
            )
            # High-water mark within the same year bucket; a different bucket
            # means the sequence has not reached this year yet, so count wins.
            current = (sequence.current_no or 0) if sequence.last_reset_year == label else 0
            new_no = max(current, count)
            if new_no == sequence.current_no and sequence.last_reset_year == label:
                continue
            sequence.current_no = new_no
            sequence.last_reset_year = label
            sequence.save(update_fields=['current_no', 'last_reset_year'])
            seeded += 1

    write(f"  advanced {seeded} journal sequence(s) past the migrated vouchers")
    return {'journal_sequences_seeded': seeded}
