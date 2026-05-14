"""
DepreciationScheduleGenerator
==============================
Builds or rebuilds the AssetDepreciationSchedule table for a given
AssetDepreciationBook.

Key behaviours
--------------
* generate()                – Full regeneration (deletes all unposted rows, rebuilds).
* regenerate_from_period()  – Prospective regeneration from a sequence number onward
                              (IAS 8 change-in-estimate; posted rows are untouched).
* UOP (Units of Production) – Rows are created with depreciation_amount = 0 and
                              units_in_period = None.  The posting service must receive
                              actual units before calling post_single_line().
"""

import calendar
from datetime import date
from decimal import Decimal

from dateutil.relativedelta import relativedelta

from .depreciation_engine import DepreciationEngine


class DepreciationScheduleGenerator:

    def __init__(self, book):
        self.book   = book
        self.engine = DepreciationEngine(book)

    # ─── Internal date helpers ────────────────────────────────────────────────

    def _month_start(self, seq: int) -> date:
        """First day of the month at sequence position seq (1-indexed)."""
        d = self.book.start_date + relativedelta(months=seq - 1)
        return date(d.year, d.month, 1)

    def _month_end(self, d: date) -> date:
        return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])

    def _period_dates(self, seq: int):
        start = self._month_start(seq)
        return start, self._month_end(start)

    # ─── Full generation ──────────────────────────────────────────────────────

    def generate(self) -> list:
        """
        Regenerate the complete schedule.

        All unposted rows are deleted first.  Posted rows for a partially-started
        book are not touched; a fresh run from scratch assumes no rows exist yet.
        Returns the list of created AssetDepreciationSchedule instances.
        """
        from accounting.asset_management.models import AssetDepreciationSchedule

        method = self.book.depreciation_method
        is_uop = method == 'UNITS_OF_PRODUCTION'

        if not is_uop and not self.book.useful_life_months:
            raise ValueError(
                f"Book '{self.book}': useful_life_months is required for {method}."
            )

        AssetDepreciationSchedule.objects.filter(book=self.book, is_posted=False).delete()

        in_service    = self.book.asset.purchase_date or self.book.start_date
        salvage       = self.book.salvage_value
        total_seq     = self.book.useful_life_months or 0
        current_bv    = self.book.cost_basis
        accumulated   = Decimal('0.00')
        rows          = []

        if is_uop:
            rows = self._generate_uop_placeholder_rows(total_seq)
        else:
            for seq in range(1, total_seq + 1):
                p_start, p_end = self._period_dates(seq)
                dep = self.engine.compute_period_depreciation(
                    sequence_no=seq,
                    current_book_value=current_bv,
                    accumulated_depreciation=accumulated,
                    period_start=p_start,
                    period_end=p_end,
                    total_sequences=total_seq,
                    is_first_period=(seq == 1),
                    in_service_date=in_service,
                )
                accumulated += dep
                closing_bv   = current_bv - dep

                rows.append(AssetDepreciationSchedule(
                    book=self.book,
                    sequence_no=seq,
                    period_start_date=p_start,
                    period_end_date=p_end,
                    opening_book_value=current_bv,
                    depreciation_amount=dep,
                    accumulated_depreciation=accumulated,
                    closing_book_value=closing_bv,
                ))
                current_bv = closing_bv
                if current_bv <= salvage:
                    break

        AssetDepreciationSchedule.objects.bulk_create(rows)

        self.book.is_schedule_generated = True
        self.book.end_date = rows[-1].period_end_date if rows else None
        self.book.save(update_fields=['is_schedule_generated', 'end_date'])

        return rows

    def _generate_uop_placeholder_rows(self, total_seq: int) -> list:
        """
        For UOP books, create placeholder rows with dep = 0.
        Actual units and amounts are filled in at posting time.
        """
        from accounting.asset_management.models import AssetDepreciationSchedule

        rows = []
        for seq in range(1, (total_seq or 120) + 1):
            p_start, p_end = self._period_dates(seq)
            rows.append(AssetDepreciationSchedule(
                book=self.book,
                sequence_no=seq,
                period_start_date=p_start,
                period_end_date=p_end,
                opening_book_value=self.book.cost_basis,
                depreciation_amount=Decimal('0.00'),
                accumulated_depreciation=Decimal('0.00'),
                closing_book_value=self.book.cost_basis,
                units_in_period=None,
            ))
        return rows

    # ─── Prospective regeneration (IAS 8 change in estimate) ─────────────────

    def regenerate_from_period(self, effective_sequence_no: int) -> list:
        """
        Delete all unposted rows from effective_sequence_no onward and rebuild.
        Posted rows before that sequence remain intact; their closing book value
        becomes the opening value of the recalculated rows.

        Raises ValueError if effective_sequence_no falls within already-posted rows.
        """
        from accounting.asset_management.models import AssetDepreciationSchedule

        last_posted = (
            AssetDepreciationSchedule.objects
            .filter(book=self.book, is_posted=True)
            .order_by('-sequence_no')
            .first()
        )
        last_posted_seq = last_posted.sequence_no if last_posted else 0

        if effective_sequence_no <= last_posted_seq:
            raise ValueError(
                f"Cannot regenerate from sequence {effective_sequence_no}: "
                f"sequence {last_posted_seq} is already posted."
            )

        AssetDepreciationSchedule.objects.filter(
            book=self.book,
            is_posted=False,
            sequence_no__gte=effective_sequence_no,
        ).delete()

        if last_posted:
            current_bv  = last_posted.closing_book_value
            accumulated = last_posted.accumulated_depreciation
        else:
            current_bv  = self.book.cost_basis
            accumulated = Decimal('0.00')

        in_service  = self.book.asset.purchase_date or self.book.start_date
        salvage     = self.book.salvage_value
        total_seq   = self.book.useful_life_months or 0
        rows        = []
        seq         = effective_sequence_no

        while seq <= total_seq and current_bv > salvage:
            p_start, p_end = self._period_dates(seq)
            dep = self.engine.compute_period_depreciation(
                sequence_no=seq,
                current_book_value=current_bv,
                accumulated_depreciation=accumulated,
                period_start=p_start,
                period_end=p_end,
                total_sequences=total_seq,
                in_service_date=in_service,
            )
            accumulated += dep
            closing_bv   = current_bv - dep

            rows.append(AssetDepreciationSchedule(
                book=self.book,
                sequence_no=seq,
                period_start_date=p_start,
                period_end_date=p_end,
                opening_book_value=current_bv,
                depreciation_amount=dep,
                accumulated_depreciation=accumulated,
                closing_book_value=closing_bv,
            ))
            current_bv = closing_bv
            seq       += 1

        AssetDepreciationSchedule.objects.bulk_create(rows)

        if rows:
            self.book.end_date = rows[-1].period_end_date
            self.book.save(update_fields=['end_date'])

        return rows

    # ─── UOP: recalculate a single row after units are entered ───────────────

    def recalculate_uop_row(self, schedule_line) -> None:
        """
        After units_in_period is set on a UOP schedule line, recalculate its
        depreciation_amount, accumulated_depreciation, and closing_book_value.
        Saves the row in place.
        """
        if schedule_line.is_posted:
            raise ValueError("Cannot recalculate an already-posted schedule line.")

        prev = (
            type(schedule_line).objects
            .filter(book=self.book, sequence_no__lt=schedule_line.sequence_no)
            .order_by('-sequence_no')
            .first()
        )
        opening_bv    = prev.closing_book_value if prev else self.book.cost_basis
        prev_accum    = prev.accumulated_depreciation if prev else Decimal('0.00')

        units_in_period = schedule_line.units_in_period or Decimal('0')
        dep = self.engine.calc_units_of_production(units_in_period)
        dep = min(dep, opening_bv - self.book.salvage_value)

        schedule_line.opening_book_value       = opening_bv
        schedule_line.depreciation_amount      = dep
        schedule_line.accumulated_depreciation = prev_accum + dep
        schedule_line.closing_book_value       = opening_bv - dep
        schedule_line.save(update_fields=[
            'opening_book_value', 'depreciation_amount',
            'accumulated_depreciation', 'closing_book_value',
        ])
