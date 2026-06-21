"""
Budget line maths + version rollups (pure, ORM-free so they unit-test in
isolation like the scheduling/optimization engines).

Money is quantised to 3 decimal places to match the DecimalField(.., 3) columns
— full_clean() rejects values with more precision otherwise.
"""

from decimal import Decimal, ROUND_HALF_UP

Q3 = Decimal('0.001')


def quantize_amount(value):
    """Round to 3dp (base/transaction money scale)."""
    return Decimal(value or 0).quantize(Q3, rounding=ROUND_HALF_UP)


def compute_line_amounts(quantity, unit_rate, fx_rate, tax_rate=Decimal('0'), recoverable=False):
    """
    Derive a line's planned and taxed amounts.

    planned_amount      = quantity × unit_rate            (transaction currency)
    planned_amount_base = planned_amount × fx_rate        (base currency)
    tax/vat             = planned_amount_base × tax_rate% (recoverable → vat, else tax)
    """
    quantity = Decimal(quantity if quantity is not None else 0)
    unit_rate = Decimal(unit_rate if unit_rate is not None else 0)
    fx_rate = Decimal(fx_rate if fx_rate is not None else 1)
    tax_rate = Decimal(tax_rate if tax_rate is not None else 0)

    planned_amount = quantity * unit_rate
    planned_amount_base = planned_amount * fx_rate

    tax_amount = Decimal('0')
    vat_amount = Decimal('0')
    if tax_rate:
        tax = planned_amount_base * tax_rate / Decimal('100')
        if recoverable:
            vat_amount = tax
        else:
            tax_amount = tax

    return {
        'planned_amount': quantize_amount(planned_amount),
        'planned_amount_base': quantize_amount(planned_amount_base),
        'tax_amount': quantize_amount(tax_amount),
        'vat_amount': quantize_amount(vat_amount),
    }


def rollup_lines(lines, contingency=Decimal('0')):
    """
    Aggregate an iterable of line dicts into category/nature totals.

    Each ``line`` needs ``planned_amount_base`` and optionally ``tax_amount``,
    ``cost_type``, ``cost_nature``. Non-recoverable tax adds to cost; recoverable
    VAT does not. ``total_planned_cost`` = Σ base + non-recoverable tax + contingency.
    """
    by_cost_type = {}
    by_nature = {'capex': Decimal('0'), 'opex': Decimal('0')}
    subtotal = Decimal('0')
    tax_total = Decimal('0')

    for ln in lines:
        amt = Decimal(ln.get('planned_amount_base') or 0)
        tax = Decimal(ln.get('tax_amount') or 0)
        cost_type = ln.get('cost_type') or 'other'
        nature = ln.get('cost_nature') or 'opex'

        by_cost_type[cost_type] = by_cost_type.get(cost_type, Decimal('0')) + amt
        by_nature[nature] = by_nature.get(nature, Decimal('0')) + amt
        subtotal += amt
        tax_total += tax

    contingency = Decimal(contingency or 0)
    total = subtotal + tax_total + contingency

    return {
        'by_cost_type': {k: quantize_amount(v) for k, v in by_cost_type.items()},
        'by_nature': {k: quantize_amount(v) for k, v in by_nature.items()},
        'subtotal_base': quantize_amount(subtotal),
        'tax_total_base': quantize_amount(tax_total),
        'contingency_base': quantize_amount(contingency),
        'total_planned_cost': quantize_amount(total),
    }
