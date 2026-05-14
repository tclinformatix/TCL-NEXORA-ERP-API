"""
AssetDepreciationPostingService
================================
Monthly GL posting service for depreciation schedule lines.

For every unposted AssetDepreciationSchedule row whose period matches the
supplied FiscalPeriod, it:

    1. Validates GL accounts are configured
    2. Creates a SUBMITTED JournalEntry
    3. Adds two JournalLines:
         Dr  Depreciation Expense Account  (P&L)
         Cr  Accumulated Depreciation Acct (Balance Sheet contra)
    4. Calls PostingEngine.post_entry() which validates, balances, and posts
    5. Stamps the schedule line is_posted=True + stores the journal_entry FK
    6. Updates book.current_book_value and book.accumulated_depreciation
    7. Closes the book if fully depreciated

UOP books: units_in_period must be set on each schedule line before calling.
           Call ScheduleGenerator.recalculate_uop_row(line) first.
"""

from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError

from accounting.models import JournalEntry, JournalLine, FiscalPeriod, Journal
from accounting.journal.posting_engine import PostingEngine


class AssetDepreciationPostingService:

    def __init__(self, journal: Journal):
        self.journal = journal
        self._engine = PostingEngine()

    # ─── Batch: post all due lines for a fiscal period ───────────────────────

    def post_for_period(
        self,
        period: FiscalPeriod,
        posted_by_name: str = 'System',
    ) -> dict:
        """
        Post every unposted schedule line whose period_end_date falls within
        the given fiscal period.

        Returns a result dict: {posted: int, skipped: int, errors: list}.
        """
        from accounting.asset_management.models import AssetDepreciationSchedule

        lines = (
            AssetDepreciationSchedule.objects
            .filter(
                is_posted=False,
                period_start_date__gte=period.start_date,
                period_end_date__lte=period.end_date,
                book__is_active=True,
                book__is_closed=False,
                book__asset__company=period.fiscal_year.company,
            )
            .select_related('book__asset__category', 'book__asset', 'book')
        )

        results = {'posted': 0, 'skipped': 0, 'errors': []}

        for line in lines:
            if line.book.depreciation_method == 'UNITS_OF_PRODUCTION':
                if not line.units_in_period:
                    results['skipped'] += 1
                    continue
                if line.depreciation_amount == Decimal('0.00'):
                    results['skipped'] += 1
                    continue

            try:
                self.post_single_line(line, period, posted_by_name)
                results['posted'] += 1
            except Exception as exc:
                results['errors'].append({
                    'schedule_line_id': str(line.id),
                    'asset_no':         line.book.asset.asset_code,
                    'sequence_no':      line.sequence_no,
                    'error':            str(exc),
                })

        return results

    # ─── Single line posting ──────────────────────────────────────────────────

    @transaction.atomic
    def post_single_line(
        self,
        sched_line,
        period: FiscalPeriod,
        posted_by_name: str = 'System',
    ) -> JournalEntry:
        """
        Post one depreciation schedule line and return the created JournalEntry.
        Raises ValidationError if accounts are missing or amount is zero.
        """
        if sched_line.is_posted:
            raise ValidationError(
                f"Schedule line {sched_line.sequence_no} for "
                f"{sched_line.book.asset.asset_code} is already posted."
            )

        book       = sched_line.book
        dep_amount = sched_line.depreciation_amount

        if dep_amount <= Decimal('0.00'):
            raise ValidationError("Depreciation amount must be greater than zero.")

        dep_exp_account  = book.effective_dep_exp_account()
        accum_dep_account = book.effective_accum_dep_account()

        if not dep_exp_account:
            raise ValidationError(
                f"Depreciation expense account not configured for asset "
                f"{book.asset.asset_code} (book: {book.book_name})."
            )
        if not accum_dep_account:
            raise ValidationError(
                f"Accumulated depreciation account not configured for asset "
                f"{book.asset.asset_code} (book: {book.book_name})."
            )

        asset    = book.asset
        currency = book.currency

        entry = JournalEntry.objects.create(
            company   = asset.company,
            journal   = self.journal,
            date      = sched_line.period_end_date,
            period    = period,
            currency  = currency,
            narration = (
                f"Depreciation – {asset.asset_code} {asset.name} | "
                f"Period {sched_line.sequence_no} "
                f"({sched_line.period_start_date} to {sched_line.period_end_date})"
            ),
            reference = f"DEP/{asset.asset_code}/{sched_line.sequence_no:04d}",
            status    = 'SUBMITTED',
        )

        JournalLine.objects.bulk_create([
            JournalLine(
                entry       = entry,
                line_no     = 1,
                account     = dep_exp_account,
                description = f"Depreciation: {asset.name}",
                debit       = dep_amount,
                credit      = Decimal('0.00'),
            ),
            JournalLine(
                entry       = entry,
                line_no     = 2,
                account     = accum_dep_account,
                description = f"Accum. Depreciation: {asset.name}",
                debit       = Decimal('0.00'),
                credit      = dep_amount,
            ),
        ])

        self._engine.post_entry(entry, create=True)

        # ── Stamp the schedule line ───────────────────────────────────────────
        sched_line.is_posted              = True
        sched_line.journal_entry          = entry
        sched_line.posted_at              = timezone.now()
        sched_line.posted_by_display_name = posted_by_name
        sched_line.save(update_fields=[
            'is_posted', 'journal_entry', 'posted_at', 'posted_by_display_name'
        ])

        # ── Update running book state ─────────────────────────────────────────
        book.accumulated_depreciation += dep_amount
        book.current_book_value       -= dep_amount
        if book.units_consumed is not None and sched_line.units_in_period:
            book.units_consumed += sched_line.units_in_period
        book.save(update_fields=['accumulated_depreciation', 'current_book_value', 'units_consumed'])

        # ── Close book if fully depreciated ──────────────────────────────────
        if book.current_book_value <= book.salvage_value:
            book.is_closed = True
            book.save(update_fields=['is_closed'])

        return entry
