"""
Line and document totals for every sales document (quotation, order, invoice, credit note).
The frontend mirrors this in ``src/utils/salesCalculations.js``; keep the two in step.

    compute_line(quantity, unit_price, discount_percent, discount_amount, tax_rate) -> LineTotals
    compute_document(lines, header_discount_percent, header_discount_amount)  -> DocumentTotals

A line discount is a percentage or an amount (the amount wins when both are given). A header
discount is spread over the lines in proportion to their net, the last line taking the rounding
remainder, and VAT is charged on what is left — so the VAT on the document is the VAT on the lines.
Money is rounded half-up to 2 places at every line step.
"""
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError

ZERO = Decimal('0')
CENT = Decimal('0.01')


def money(value):
    return Decimal(str(value or 0)).quantize(CENT, ROUND_HALF_UP)


def _dec(value):
    return Decimal(str(value if value not in (None, '') else 0))


@dataclass
class LineTotals:
    gross: Decimal
    line_discount: Decimal
    header_discount: Decimal
    net: Decimal
    tax_rate: Decimal
    tax: Decimal
    total: Decimal

    @property
    def discount(self):
        return self.line_discount + self.header_discount


@dataclass
class DocumentTotals:
    lines: list = field(default_factory=list)
    gross: Decimal = ZERO
    line_discount: Decimal = ZERO
    header_discount: Decimal = ZERO
    net: Decimal = ZERO
    tax: Decimal = ZERO
    total: Decimal = ZERO

    @property
    def discount(self):
        return self.line_discount + self.header_discount


def compute_line(quantity, unit_price, discount_percent=0, discount_amount=0, tax_rate=0, header_discount=0):
    quantity, unit_price = _dec(quantity), _dec(unit_price)
    discount_percent, discount_amount, tax_rate = _dec(discount_percent), _dec(discount_amount), _dec(tax_rate)
    if quantity < ZERO or unit_price < ZERO:
        raise ValidationError('Quantity and price cannot be negative.')
    if not ZERO <= discount_percent <= 100:
        raise ValidationError('A discount percentage must be between 0 and 100.')
    gross = money(quantity * unit_price)
    line_discount = money(discount_amount) if discount_amount else money(gross * discount_percent / 100)
    if line_discount > gross:
        raise ValidationError(f'The line discount {line_discount:,.2f} is more than the line value {gross:,.2f}.')
    header_discount = money(header_discount)
    net = gross - line_discount - header_discount
    tax = money(net * tax_rate / 100)
    return LineTotals(gross, line_discount, header_discount, net, tax_rate, tax, net + tax)


def compute_document(lines, header_discount_percent=0, header_discount_amount=0):
    """
    ``lines``: iterable of dicts with quantity, unit_price, discount_percent, discount_amount,
    tax_rate. Returns DocumentTotals whose ``lines`` are LineTotals in the same order.
    """
    lines = list(lines)
    before_header = [compute_line(l.get('quantity'), l.get('unit_price'), l.get('discount_percent'),
                                  l.get('discount_amount'), l.get('tax_rate')) for l in lines]
    base = sum((t.net for t in before_header), ZERO)
    header_percent, header_amount = _dec(header_discount_percent), _dec(header_discount_amount)
    if not ZERO <= header_percent <= 100:
        raise ValidationError('The order discount percentage must be between 0 and 100.')
    header = money(header_amount) if header_amount else money(base * header_percent / 100)
    if header > base:
        raise ValidationError(f'The order discount {header:,.2f} is more than the order value {base:,.2f}.')

    shares, remaining = [], header
    for index, totals in enumerate(before_header):
        if index == len(before_header) - 1:
            share = remaining
        else:
            share = money(header * totals.net / base) if base else ZERO
            remaining -= share
        shares.append(share)

    result = DocumentTotals()
    for line, share in zip(lines, shares):
        totals = compute_line(line.get('quantity'), line.get('unit_price'), line.get('discount_percent'),
                              line.get('discount_amount'), line.get('tax_rate'), header_discount=share)
        result.lines.append(totals)
        result.gross += totals.gross
        result.line_discount += totals.line_discount
        result.header_discount += totals.header_discount
        result.net += totals.net
        result.tax += totals.tax
        result.total += totals.total
    return result
