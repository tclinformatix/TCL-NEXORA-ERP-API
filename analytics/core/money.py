"""
Money on the wire.

Lifted out of `analytics/finance/service.py` when the second and third finance
modules needed the same two functions. Both are one line and both are
load-bearing, which is exactly the kind of thing that gets quietly reimplemented
slightly differently in a fourth module.

## Amounts are STRINGS

Every amount an analytics endpoint returns is a decimal string, never a JSON
number. This ledger's debits and credits are both 27,920,020,089.069; a float
cannot hold that, and `JSON.parse` on the client would silently hand back
27920020089.07. The frontend converts once, for display and arithmetic, and
never sends a number back.
"""
from decimal import Decimal

ZERO = Decimal('0.00')

#: Two places, which is what every accounting report in this service prints.
CENTS = Decimal('0.01')


def money(value):
    """A Decimal, int, float or None as a 2-place decimal string."""
    return str(Decimal(str(value or 0)).quantize(CENTS))


def present(account_type, signed):
    """
    A signed `debit - credit` balance shown the way the statement shows it.

    Assets and expenses are debit-natured, so their signed balance is already
    the presentation figure. Liabilities, equity and income are credit-natured,
    so theirs is negated -- otherwise every liability on the page reads as a
    negative number and the balance sheet appears not to balance.

    Delegates the nature question to `accounting.reports.base.domain`, which
    already spells BOTH vocabularies this deployment uses (`INCOME`/`REVENUE`,
    `EXPENDITURE`/`EXPENSE`, `EQUITY & LIABILITIES`/`LIABILITY`). A local guess
    at the nature is how a chart of accounts reports its income as zero.
    """
    from accounting.reports.base.domain import is_debit_nature

    value = Decimal(str(signed or 0))
    return value if is_debit_nature(account_type) else -value


def to_decimal(value):
    """A Decimal from anything the ORM or a service might hand back, defaulting to zero."""
    return Decimal(str(value or 0))


def ratio(part, whole):
    """
    `part / whole` as a float percentage, or `None`.

    `None` -- not zero -- for a zero, absent or negative denominator. A margin
    on no income is not a zero margin, and a dial pinned at zero makes a
    different and untrue claim. Every caller renders `None` as an em dash.
    """
    part = to_decimal(part)
    whole = to_decimal(whole)
    if whole <= 0:
        return None
    return float(part / whole * 100)
