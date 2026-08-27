"""
Decimal handling shared by every migrator.

Two rules, both learned the hard way.

**Quantize to what the column stores, before deriving anything from it.**
``ModelSettings.DECIMAL_PLACES`` is 3. Computing a total from unrounded inputs
produces a number the database cannot hold, so the stored value silently
disagrees with ``quantity x rate`` as the record displays it. Wave 6 lost four
journal entries to 0.001 of drift this way.

**Round the way Nexora rounds.** Python's ``Decimal.quantize`` defaults to
ROUND_HALF_EVEN (banker's rounding); Nexora's own models round HALF_UP —
``Requisition.calculate_total_amount()`` and ``RequisitionLineItem.save()`` both
pass ``rounding=ROUND_HALF_UP`` explicitly, and so does MSSQL's ``ROUND``. The
difference only shows on values sitting exactly on a half, but when it shows it
is permanent: wave 8 found 10 requisition quantities that banker's rounding put
one thousandth below what Nexora itself would have stored, worth 61.45 Taka
across a 3.46-billion book.
"""
from decimal import Decimal, ROUND_HALF_UP

from system_manager.utils.model_utils import ModelSettings

#: The smallest value a Nexora decimal column can hold, as a quantum.
QUANTUM = Decimal(1).scaleb(-ModelSettings.DECIMAL_PLACES)

ZERO = Decimal('0').quantize(QUANTUM)


def dec(value, quantum=QUANTUM):
    """A source value as a Decimal at the precision Nexora stores, rounded HALF_UP."""
    if value in (None, ''):
        return Decimal('0').quantize(quantum, rounding=ROUND_HALF_UP)
    return Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_UP)


def money(value, quantum=QUANTUM):
    """
    Quantize an already-Decimal result — a product or a sum — the same way.

    Separate from ``dec`` only for readability at call sites: ``dec`` converts
    a *source* value, ``money`` rounds a value this code just computed.
    """
    return Decimal(value).quantize(quantum, rounding=ROUND_HALF_UP)


def raw(value):
    """
    A source value as a Decimal at **its own** precision, unrounded.

    The counterpart to ``dec``: use it for a factor that is about to be
    multiplied, where rounding first would move the answer.
    """
    if value in (None, ''):
        return Decimal('0')
    return Decimal(str(value))


def product(left, right, quantum=QUANTUM):
    """
    ``left x right`` computed at source precision and quantized **once**.

    This is not the same number as ``dec(left) * dec(right)``, and the
    difference is not academic. ``Erp.PurchaseOrderDetail`` stores rates as
    ``decimal(18,9)``; Nexora's columns hold 3 decimal places. Rounding a rate
    of 7.632400000 down to 7.632 and *then* multiplying by 17 360 loses 6.94
    Taka on one line — enough to make a purchase order disagree with the screen
    it was copied from, which is how the wave 10 cross-check found it.

    The stored ``unit_price`` still has to be the 3-dp value, because that is
    what the column holds. So a line whose source rate is finer than 3 dp will
    show a total that is not exactly its own quantity times its own displayed
    price. That is the honest trade: the rate cannot be represented, the money
    can, and the money is what anyone reconciles.
    """
    return (raw(left) * raw(right)).quantize(quantum, rounding=ROUND_HALF_UP)
