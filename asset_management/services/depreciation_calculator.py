"""
DepreciationCalculator
----------------------
Pure calculation logic — no DB access, no side effects.
All three depreciation methods from DepreciationMethod choices are supported.

Methods:
  1. STRAIGHT_LINE          — (cost - residual) / useful_life_months
  2. STRAIGHT_LINE_PERCENT  — cost * (annual_rate / 100) / 12
  3. DIMINISHING            — NBV * (annual_rate / 100) / 12
"""

from decimal import Decimal, ROUND_HALF_UP


class DepreciationCalculator:

    @staticmethod
    def _round(value: Decimal) -> Decimal:
        return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    @classmethod
    def monthly_amount(
        cls,
        method: str,
        cost: Decimal,
        residual_value: Decimal,
        useful_life_months: int,
        annual_rate_percent: Decimal,
        accumulated_depreciation: Decimal,
    ) -> Decimal:
        """
        Returns the depreciation amount for one month.

        Args:
            method:                   DepreciationMethod value
            cost:                     original purchase cost
            residual_value:           estimated scrap / salvage value
            useful_life_months:       total useful life in months
            annual_rate_percent:      e.g. Decimal("10.00") = 10% per year
            accumulated_depreciation: total depreciation posted so far

        Returns:
            Decimal — monthly depreciation amount (>= 0, never exceeds remaining depreciable value)
        """
        cost             = Decimal(str(cost))
        residual_value   = Decimal(str(residual_value))
        accumulated      = Decimal(str(accumulated_depreciation))
        nbv              = cost - accumulated

        # Asset is fully depreciated — nothing left to post
        if nbv <= residual_value:
            return Decimal("0")

        if method == "STRAIGHT_LINE":
            if not useful_life_months or useful_life_months <= 0:
                raise ValueError("useful_life_months must be > 0 for STRAIGHT_LINE method.")
            depreciable = cost - residual_value
            amount = depreciable / Decimal(str(useful_life_months))

        elif method == "STRAIGHT_LINE_PERCENT":
            if not annual_rate_percent or annual_rate_percent <= 0:
                raise ValueError("annual_rate_percent must be > 0 for STRAIGHT_LINE_PERCENT method.")
            amount = cost * (annual_rate_percent / Decimal("100")) / Decimal("12")

        elif method == "DIMINISHING":
            if not annual_rate_percent or annual_rate_percent <= 0:
                raise ValueError("annual_rate_percent must be > 0 for DIMINISHING method.")
            amount = nbv * (annual_rate_percent / Decimal("100")) / Decimal("12")

        else:
            raise ValueError(f"Unknown depreciation method: '{method}'.")

        # Clamp: never depreciate below residual value
        max_allowed = nbv - residual_value
        amount = min(cls._round(amount), max_allowed)

        return max(amount, Decimal("0"))

    @classmethod
    def net_book_value(cls, cost: Decimal, accumulated_depreciation: Decimal) -> Decimal:
        return Decimal(str(cost)) - Decimal(str(accumulated_depreciation))