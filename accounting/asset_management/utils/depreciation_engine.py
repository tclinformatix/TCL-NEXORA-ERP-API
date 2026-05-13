"""
DepreciationEngine
==================
Core depreciation calculation engine supporting five methods and six conventions.

Methods
-------
STRAIGHT_LINE       – Fixed monthly charge over useful life
DECLINING_BALANCE   – Rate × current book value (configurable multiplier)
DOUBLE_DECLINING    – 200% declining balance shortcut
SUM_OF_YEARS_DIGITS – SYD fraction × depreciable base
UNITS_OF_PRODUCTION – Rate per unit × actual units consumed

Conventions (first/last period fraction)
-----------------------------------------
FULL_MONTH  – Full month regardless of in-service day
HALF_MONTH  – Full if in-service by 15th, half if after 15th
HALF_YEAR   – 50% of annual charge in first and last year
FULL_YEAR   – 100% in first year
MID_QUARTER – Pro-rate based on mid-point of acquisition quarter
ACTUAL_DAYS – Exact day count within the period
"""

import calendar
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional


class DepreciationEngine:

    ROUND_PLACES = Decimal('0.01')

    def __init__(self, book):
        self.book = book

    # ─── Internal helpers ────────────────────────────────────────────────────

    def _round(self, value: Decimal) -> Decimal:
        return value.quantize(self.ROUND_PLACES, rounding=ROUND_HALF_UP)

    def _days_in_month(self, d: date) -> int:
        return calendar.monthrange(d.year, d.month)[1]

    # ─── Convention: first-period fraction ──────────────────────────────────

    def first_period_fraction(
        self,
        period_start: date,
        period_end: date,
        in_service_date: date,
    ) -> Decimal:
        """
        Returns a Decimal fraction (0 < f ≤ 1) representing the portion of the
        first period that should bear depreciation.
        """
        conv = self.book.convention

        if conv == 'FULL_MONTH':
            return Decimal('1.0')

        if conv == 'HALF_MONTH':
            return Decimal('1.0') if in_service_date.day <= 15 else Decimal('0.5')

        if conv == 'HALF_YEAR':
            return Decimal('0.5')

        if conv == 'FULL_YEAR':
            return Decimal('1.0')

        if conv == 'MID_QUARTER':
            # Quarter containing the in-service date
            q_start_month = ((in_service_date.month - 1) // 3) * 3 + 1
            q_end_month   = min(q_start_month + 2, 12)
            q_start = date(in_service_date.year, q_start_month, 1)
            q_end   = date(
                in_service_date.year, q_end_month,
                calendar.monthrange(in_service_date.year, q_end_month)[1]
            )
            total_days     = (q_end - q_start).days + 1
            remaining_days = (q_end - in_service_date).days + 1
            return Decimal(str(remaining_days)) / Decimal(str(total_days))

        if conv == 'ACTUAL_DAYS':
            month_days   = self._days_in_month(period_start)
            active_days  = month_days - in_service_date.day + 1
            return Decimal(str(max(active_days, 0))) / Decimal(str(month_days))

        return Decimal('1.0')

    # ─── Method implementations ──────────────────────────────────────────────

    def _sl_monthly(self, depreciable_base: Decimal, useful_life_months: int) -> Decimal:
        return depreciable_base / Decimal(str(useful_life_months))

    def calc_straight_line(
        self,
        current_book_value: Decimal,
        accumulated: Decimal,
        sequence_no: int,
        total_sequences: int,
        first_period_fraction: Decimal,
    ) -> Decimal:
        depreciable_base = self.book.depreciable_base()
        salvage          = self.book.salvage_value
        life             = self.book.useful_life_months

        monthly = self._sl_monthly(depreciable_base, life)

        if sequence_no == total_sequences:
            # Last period: clear remaining above salvage to avoid rounding drift
            return max(current_book_value - salvage, Decimal('0.00'))

        dep = monthly * (first_period_fraction if sequence_no == 1 else Decimal('1.0'))
        return self._round(dep)

    def calc_declining_balance(
        self,
        current_book_value: Decimal,
        rate_multiplier: Decimal,
        sequence_no: int,
        first_period_fraction: Decimal,
    ) -> Decimal:
        life_months  = self.book.useful_life_months
        annual_rate  = rate_multiplier / Decimal(str(life_months / 12))
        monthly_rate = annual_rate / Decimal('12')
        dep = current_book_value * monthly_rate
        if sequence_no == 1:
            dep *= first_period_fraction
        max_dep = current_book_value - self.book.salvage_value
        return self._round(min(dep, max_dep))

    def calc_sum_of_years_digits(
        self,
        sequence_no: int,
        first_period_fraction: Decimal,
    ) -> Decimal:
        depreciable_base = self.book.depreciable_base()
        n   = self.book.useful_life_months
        syd = Decimal(str(n * (n + 1))) / Decimal('2')
        remaining = Decimal(str(n - sequence_no + 1))
        dep = (remaining / syd) * depreciable_base
        if sequence_no == 1:
            dep *= first_period_fraction
        return self._round(dep)

    def calc_units_of_production(self, units_in_period: Decimal) -> Decimal:
        depreciable_base = self.book.depreciable_base()
        total_units      = self.book.useful_life_units or Decimal('1')
        if total_units <= Decimal('0'):
            return Decimal('0.00')
        rate = depreciable_base / total_units
        return self._round(rate * units_in_period)

    # ─── Main dispatcher ─────────────────────────────────────────────────────

    def compute_period_depreciation(
        self,
        sequence_no: int,
        current_book_value: Decimal,
        accumulated_depreciation: Decimal,
        period_start: date,
        period_end: date,
        total_sequences: int,
        units_in_period: Optional[Decimal] = None,
        is_first_period: bool = False,
        in_service_date: Optional[date] = None,
    ) -> Decimal:
        """
        Returns the depreciation amount for a single period.

        Guards:
        - Never depreciates below salvage value.
        - Returns 0 if book is already at/below salvage.
        """
        salvage = self.book.salvage_value
        max_dep = current_book_value - salvage
        if max_dep <= Decimal('0.00'):
            return Decimal('0.00')

        frac = Decimal('1.0')
        if is_first_period and in_service_date:
            frac = self.first_period_fraction(period_start, period_end, in_service_date)

        method = self.book.depreciation_method

        if method == 'STRAIGHT_LINE':
            dep = self.calc_straight_line(
                current_book_value, accumulated_depreciation,
                sequence_no, total_sequences, frac
            )

        elif method == 'DECLINING_BALANCE':
            rate = self.book.declining_balance_rate or Decimal('1.0')
            dep  = self.calc_declining_balance(current_book_value, rate, sequence_no, frac)

        elif method == 'DOUBLE_DECLINING':
            dep = self.calc_declining_balance(current_book_value, Decimal('2.0'), sequence_no, frac)

        elif method == 'SUM_OF_YEARS_DIGITS':
            dep = self.calc_sum_of_years_digits(sequence_no, frac)

        elif method == 'UNITS_OF_PRODUCTION':
            dep = self.calc_units_of_production(units_in_period or Decimal('0'))

        else:
            dep = Decimal('0.00')

        return min(dep, max_dep)
