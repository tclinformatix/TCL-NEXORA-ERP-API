"""
Amount rules for purchase orders, enforced on every write path (PO create / header update,
line create / bulk create / update / delete, submit) so that no API caller — not only the
frontend — can store a PO whose arithmetic makes no sense.

The arithmetic lives here too, and `recalculate_po_totals` uses it, so a check can never
disagree with the totals that are actually stored:

    gross       = qty × unit price                       (3 dp, HALF_UP)
    taxable     = gross − line discount                  (VAT/AIT are charged on the discounted value)
    vat / ait   = taxable × line rate / 100              (3 dp, HALF_UP; a tax code's rate wins)
    line total  = taxable + vat − ait
    lines total = Σ line total
    grand total = lines total + Σ added adjustments − Σ deducted adjustments

Every addition and deduction is applied exactly once: VAT, AIT and line discounts inside each
line total; PO-level adjustments (after tax) only in the grand total. How adjustments reach
item cost on receipt is po_costing's job. The PO's default VAT /
AIT rates are never applied — they only pre-fill new lines.

Checks project the result *before* anything is saved. The write paths catch exceptions and
return a 400 inside ``transaction.atomic``, which commits whatever was written first — so
validating after the save would not roll anything back.

Legacy data is not held hostage: a rule only runs when a value it depends on actually
changes, and a negative grand total is only refused when the write makes it worse.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.core.exceptions import ObjectDoesNotExist

_THREE = Decimal('0.001')
_ZERO = Decimal('0')
_HUNDRED = Decimal('100')

ADD = 'ADD'
DEDUCT = 'DEDUCT'
MAX_ADJUSTMENTS = 50

LINE_AMOUNT_FIELDS = (
    'ordered_quantity', 'unit_price',
    'value_added_tax_percentage', 'advance_income_tax_percentage',
    'discount_amount',
)


class POAmountError(Exception):
    """One or more amount rules failed. ``messages`` is safe to show to the user."""

    def __init__(self, messages):
        self.messages = [messages] if isinstance(messages, str) else list(messages)
        super().__init__(' '.join(self.messages))


def to_decimal(value, label, default=None):
    """Parse a payload value. Blank → ``default`` (or an error when there is none)."""
    if value is None or value == '':
        if default is not None:
            return default
        raise POAmountError(f'{label} is required.')
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise POAmountError(f'{label} must be a number.')
    if not parsed.is_finite():
        raise POAmountError(f'{label} must be a number.')
    return parsed


def _q(value):
    return value.quantize(_THREE, rounding=ROUND_HALF_UP)


def line_figures(line):
    """The stored figures for one line, exactly as ``recalculate_po_totals`` computes them."""
    try:
        vat_pct = line.vat_tax_code.rate if line.vat_tax_code_id else line.value_added_tax_percentage
        ait_pct = line.ait_tax_code.rate if line.ait_tax_code_id else line.advance_income_tax_percentage
    except ObjectDoesNotExist:
        raise POAmountError('The selected VAT or AIT tax code does not exist.')
    vat_pct = vat_pct or _ZERO
    ait_pct = ait_pct or _ZERO
    discount = line.discount_amount or _ZERO

    gross = _q((line.unit_price or _ZERO) * (line.ordered_quantity or _ZERO))
    taxable = gross - discount
    vat = _q(taxable * vat_pct / _HUNDRED)
    ait = _q(taxable * ait_pct / _HUNDRED)
    return {
        'vat_pct': vat_pct,
        'ait_pct': ait_pct,
        'gross': gross,
        'taxable': taxable,
        'vat': vat,
        'ait': ait,
        'discount': discount,
        'line_total': _q(taxable + vat - ait),
    }


def _adj_attr(adj, name, default=None):
    return adj.get(name, default) if isinstance(adj, dict) else getattr(adj, name, default)


def adjustment_totals(adjustments, in_item_cost=None):
    """
    (Σ added, Σ deducted) for adjustment rows or dicts with ``direction`` and ``amount``.
    ``in_item_cost`` True / False narrows to rows that are / are not part of item cost.
    """
    added = deducted = _ZERO
    for adj in adjustments:
        if in_item_cost is not None and bool(_adj_attr(adj, 'in_item_cost', True)) != in_item_cost:
            continue
        amount = _adj_attr(adj, 'amount') or _ZERO
        if _adj_attr(adj, 'direction') == ADD:
            added += amount
        else:
            deducted += amount
    return added, deducted


def po_totals(lines, adjustments=()):
    """Header totals for a set of lines (saved or not) plus PO-level adjustments."""
    subtotal = total_vat = total_ait = line_discounts = _ZERO
    for line in lines:
        f = line_figures(line)
        subtotal += f['gross']
        total_vat += f['vat']
        total_ait += f['ait']
        line_discounts += f['discount']
    added, deducted = adjustment_totals(adjustments)
    return {
        'subtotal': subtotal,
        'value_added_tax_amount': total_vat,
        'advance_income_tax_amount': total_ait,
        'discount_amount': line_discounts,
        'grand_total': _q(subtotal + total_vat - total_ait - line_discounts + added - deducted),
    }


def parse_adjustments(raw):
    """
    Validate an ``adjustments`` payload and return clean dicts
    ``{'name', 'direction', 'amount'}`` in the order given. Raises POAmountError.
    """
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)):
        raise POAmountError('Adjustments must be a list.')
    if len(raw) > MAX_ADJUSTMENTS:
        raise POAmountError(f'A purchase order can have at most {MAX_ADJUSTMENTS} adjustments.')

    errors, clean = [], []
    for idx, item in enumerate(raw, start=1):
        label = f'Adjustment {idx}'
        if not isinstance(item, dict):
            errors.append(f'{label}: must be an object with name, direction and amount.')
            continue
        name = str(item.get('name') or '').strip()
        direction = str(item.get('direction') or '').strip().upper()
        if not name:
            errors.append(f'{label}: name is required.')
        elif len(name) > 200:
            errors.append(f'{label}: name must be 200 characters or fewer.')
        if direction not in (ADD, DEDUCT):
            errors.append(f'{label}: direction must be ADD or DEDUCT.')
        in_item_cost = item.get('in_item_cost', True)
        if isinstance(in_item_cost, str):
            in_item_cost = in_item_cost.strip().lower() not in ('false', '0', 'no', '')
        elif in_item_cost is None:
            in_item_cost = True
        try:
            amount = to_decimal(item.get('amount'), f'{label}: amount')
        except POAmountError as exc:
            errors.extend(exc.messages)
            continue
        if amount <= _ZERO:
            errors.append(
                f'{label}: amount must be greater than zero — choose Deduct instead of a negative amount.'
            )
        elif amount != _q(amount):
            errors.append(f'{label}: amount can have at most 3 decimal places.')
        clean.append({'name': name, 'direction': direction, 'amount': amount,
                      'in_item_cost': bool(in_item_cost)})
    raise_if(errors)
    return clean


def _rate_error(value, label):
    if value < _ZERO or value > _HUNDRED:
        return f'{label} must be between 0 and 100.'
    return None


def line_amount_errors(line, changed=None, label=None):
    """
    Rule violations for one (possibly unsaved) line.

    ``changed`` is the set of amount fields this write changes; ``None`` means a new line,
    where every rule applies.
    """
    def touches(*fields):
        return changed is None or any(f in changed for f in fields)

    prefix = f'{label}: ' if label else ''
    errors = []
    qty = line.ordered_quantity if line.ordered_quantity is not None else _ZERO
    price = line.unit_price if line.unit_price is not None else _ZERO
    discount = line.discount_amount if line.discount_amount is not None else _ZERO

    if touches('ordered_quantity') and qty <= _ZERO:
        errors.append(f'{prefix}Ordered quantity must be greater than zero.')
    if touches('unit_price') and price < _ZERO:
        errors.append(f'{prefix}Unit price cannot be negative.')
    if touches('value_added_tax_percentage'):
        err = _rate_error(line.value_added_tax_percentage or _ZERO, 'VAT %')
        if err:
            errors.append(prefix + err)
    if touches('advance_income_tax_percentage'):
        err = _rate_error(line.advance_income_tax_percentage or _ZERO, 'AIT %')
        if err:
            errors.append(prefix + err)
    if touches('discount_amount') and discount < _ZERO:
        errors.append(f'{prefix}Discount cannot be negative.')
    if touches('ordered_quantity', 'unit_price', 'discount_amount') and discount >= _ZERO:
        gross = _q(price * qty)
        if discount > gross:
            errors.append(
                f'{prefix}Discount ({discount:,.3f}) cannot exceed the line\'s gross amount '
                f'({gross:,.3f} = quantity × unit price).'
            )
    return errors


def header_amount_errors(*, default_vat=None, default_ait=None):
    """Rule violations for the PO's default rates. Pass only the values being written."""
    errors = []
    if default_vat is not None:
        err = _rate_error(default_vat, 'Default VAT %')
        if err:
            errors.append(err)
    if default_ait is not None:
        err = _rate_error(default_ait, 'Default AIT %')
        if err:
            errors.append(err)
    return errors


def grand_total_error(projected, current=None):
    """
    Refuse a negative grand total — unless the PO was already at or below it, so a write that
    leaves legacy data no worse (or improves it) still goes through.
    """
    if projected >= _ZERO:
        return None
    if current is not None and projected >= current:
        return None
    return (
        f'This change would make the grand total negative ({projected:,.3f}). '
        'Reduce the deductions (adjustments or line discounts) first.'
    )


def _item_cost_excess(lines, adjustments):
    added, deducted = adjustment_totals(adjustments, in_item_cost=True)
    goods = sum((line_figures(line)['taxable'] for line in lines), _ZERO)
    return (deducted - added) - goods, deducted - added, goods


def item_cost_error(lines, adjustments, current_lines=None, current_adjustments=None):
    """
    Adjustments that are part of item cost spread over the lines' taxable value. Their net
    deduction can't exceed that value, or received goods would carry a negative cost.
    Pass saved or unsaved lines and adjustment rows or clean dicts. With ``current_*`` given,
    a PO already over the limit is only refused when the write makes it worse.
    """
    excess, net_deduction, goods = _item_cost_excess(lines, adjustments)
    if excess <= _ZERO:
        return None
    if current_lines is not None:
        current_excess = _item_cost_excess(current_lines, current_adjustments or [])[0]
        if excess <= current_excess:
            return None
    return (
        f'Deductions marked as part of item cost ({net_deduction:,.3f}) exceed the goods value '
        f'after line discounts ({goods:,.3f}). Reduce them, or mark part of them as not part of '
        f'item cost.'
    )


def raise_if(errors):
    errors = [e for e in errors if e]
    if errors:
        raise POAmountError(errors)


def error_response_body(exc):
    """The shape the PO endpoints already use for 400s, plus the full list."""
    return {'error': ' '.join(exc.messages), 'errors': exc.messages}
