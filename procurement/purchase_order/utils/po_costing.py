"""
Purchase costing: how a PO's discounts and adjustments reach item cost, the GR-IR clearing
account and the supplier's bill. Every consumer (PO detail, GRN approval, payable record,
vendor bill) calls this module, so the three places the same money appears can't disagree.

Rules (IAS 2 §10–11 cost of purchase):

  * Line discounts reduce the line's cost.
  * Each PO adjustment is spread over the PO lines by their taxable value (gross − discount),
    falling back to quantity, then equal shares; largest-remainder rounding to 0.001, so the
    shares add up to the adjustment exactly.
  * An adjustment "in item cost" (freight, insurance, a trade discount, a rebate) moves the
    line's cost. One that is not (installation, an admin fee) is booked to the configured
    account when the bill posts; it never touches stock.
  * VAT is recoverable and AIT is a withholding, so neither is ever part of cost.

A receipt of q out of ordered Q takes q/Q of each component. The receipt that completes the
line takes whatever is left instead, so partial receipts never leave a rounding residue. Bills
split a GRN line's booked amounts the same way by billed quantity.

Snapshots: GRN approval stores what it booked on the GRN line (``cost_basis`` set). The bill
clears exactly those numbers. A line approved before this existed has no snapshot; its shares
are rebuilt proportionally and its GR-IR clearing keeps the legacy PO-price formula.
"""
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP

from django.core.exceptions import ValidationError

_THREE = Decimal('0.001')
_ZERO = Decimal('0')
_ONE = Decimal('1')

ADD = 'ADD'
COST_BASIS = 'PO_NET_V1'


def q3(value):
    return (value or _ZERO).quantize(_THREE, rounding=ROUND_HALF_UP)


def _signed(direction, amount):
    return amount if direction == ADD else -amount


# ── Allocation ─────────────────────────────────────────────────────────────────

def allocate(total, bases):
    """
    Split ``total`` (≥ 0, 3 dp) across ``bases`` proportionally. Shares are 3 dp and sum to
    ``total`` exactly (largest remainder; ties go to the earlier base).
    """
    total = q3(total)
    count = len(bases)
    if count == 0:
        return []
    bases = [max(_ZERO, Decimal(b or 0)) for b in bases]
    basis_sum = sum(bases, _ZERO)
    if basis_sum <= _ZERO:
        bases = [_ONE] * count
        basis_sum = Decimal(count)

    raw = [total * b / basis_sum for b in bases]
    floors = [r.quantize(_THREE, rounding=ROUND_DOWN) for r in raw]
    leftover_units = int(((total - sum(floors, _ZERO)) / _THREE).to_integral_value(rounding=ROUND_HALF_UP))
    order = sorted(range(count), key=lambda i: (-(raw[i] - floors[i]), i))
    for i in order[:max(0, leftover_units)]:
        floors[i] += _THREE
    return floors


def _line_bases(lines, figures):
    """Taxable value per line; quantity when every line is free; equal otherwise."""
    taxable = [figures[line.pk]['taxable'] for line in lines]
    if sum(taxable, _ZERO) > _ZERO:
        return taxable
    quantities = [line.ordered_quantity or _ZERO for line in lines]
    if sum(quantities, _ZERO) > _ZERO:
        return quantities
    return [_ONE] * len(lines)


def po_cost_plan(po, lines=None, adjustments=None):
    """
    The PO-level cost split, per PO line id::

        {line_id: {
            'ordered_quantity', 'unit_price', 'gross', 'discount', 'taxable',
            'adjustments': [{'id', 'name', 'direction', 'in_item_cost', 'amount'}],  # this line's share
            'item_cost_adjustment',   # signed Σ of in-item-cost shares
            'other_adjustment',       # signed Σ of shares not in item cost
            'item_cost',              # taxable + item_cost_adjustment (PO currency)
            'unit_item_cost',         # item_cost / ordered qty (PO currency, 6 dp)
        }}

    ``lines`` / ``adjustments`` may be passed to avoid queries (or to project unsaved rows).
    """
    from procurement.purchase_order.utils.po_amount_rules import line_figures

    if lines is None:
        lines = list(po.line_items.select_related('vat_tax_code', 'ait_tax_code').order_by('line_no', 'pk'))
    if adjustments is None:
        adjustments = list(po.adjustments.all())

    figures = {line.pk: line_figures(line) for line in lines}
    bases = _line_bases(lines, figures)

    plan = {}
    for line in lines:
        f = figures[line.pk]
        plan[line.pk] = {
            'ordered_quantity': line.ordered_quantity or _ZERO,
            'unit_price': line.unit_price or _ZERO,
            'gross': f['gross'],
            'discount': f['discount'],
            'taxable': f['taxable'],
            'adjustments': [],
            'item_cost_adjustment': _ZERO,
            'other_adjustment': _ZERO,
        }

    for adj in adjustments:
        in_item_cost = bool(getattr(adj, 'in_item_cost', True))
        shares = allocate(adj.amount or _ZERO, bases)
        for line, share in zip(lines, shares):
            entry = plan[line.pk]
            entry['adjustments'].append({
                'id': adj.pk, 'name': adj.name, 'direction': adj.direction,
                'in_item_cost': in_item_cost, 'amount': share,
            })
            key = 'item_cost_adjustment' if in_item_cost else 'other_adjustment'
            entry[key] += _signed(adj.direction, share)

    for entry in plan.values():
        entry['item_cost'] = entry['taxable'] + entry['item_cost_adjustment']
        qty = entry['ordered_quantity']
        entry['unit_item_cost'] = (
            (entry['item_cost'] / qty).quantize(Decimal('0.000001'), rounding=ROUND_HALF_UP)
            if qty > _ZERO else _ZERO
        )
    return plan


# ── Partial shares (receipts and bills) ────────────────────────────────────────

def _components(discount, adjustments):
    """Flatten into {key: amount} so receipt and bill shares use one routine."""
    out = {'discount': discount or _ZERO}
    for adj in adjustments:
        out[f"adj:{adj['id']}"] = adj['amount'] or _ZERO
    return out


def _share(totals, qty, whole_qty, prior_qty, prior_components):
    """
    ``qty`` of ``whole_qty`` takes its proportional part of each component — or, when it
    completes the whole, the component less what earlier parts already took.
    """
    completes = whole_qty > _ZERO and prior_qty + qty >= whole_qty
    out = {}
    for key, total in totals.items():
        if completes:
            taken = sum((p.get(key, _ZERO) for p in prior_components), _ZERO)
            out[key] = max(_ZERO, q3(total - taken)) if total >= _ZERO else q3(total - taken)
        elif whole_qty > _ZERO:
            out[key] = q3(total * qty / whole_qty)
        else:
            out[key] = _ZERO
    return out


def _expand(adjustment_meta, components):
    """Back from flat components to (discount, adjustment rows)."""
    rows = []
    for meta in adjustment_meta:
        rows.append({**meta, 'amount': components.get(f"adj:{meta['id']}", _ZERO)})
    return components.get('discount', _ZERO), rows


def breakdown_totals(adjustments):
    """(signed Σ in item cost, signed Σ not in item cost) for share rows."""
    item_cost = other = _ZERO
    for adj in adjustments:
        signed = _signed(adj['direction'], Decimal(str(adj['amount'] or 0)))
        if adj.get('in_item_cost', True):
            item_cost += signed
        else:
            other += signed
    return item_cost, other


def _json_rows(adjustments):
    return [
        {**adj, 'id': adj['id'], 'amount': str(q3(Decimal(str(adj['amount'] or 0))))}
        for adj in adjustments
    ]


def _rows_from_json(rows):
    return [{**row, 'amount': Decimal(str(row.get('amount') or 0))} for row in (rows or [])]


def _grn_line_components(grn_line, plan_line):
    """The discount/adjustment shares a (possibly legacy) GRN line took."""
    if grn_line.cost_basis:
        return _components(grn_line.po_discount_amount, _rows_from_json(grn_line.adjustment_breakdown))
    totals = _components(plan_line['discount'], plan_line['adjustments'])
    ordered = plan_line['ordered_quantity']
    received = grn_line.received_quantity or _ZERO
    return {k: (q3(v * received / ordered) if ordered > _ZERO else _ZERO) for k, v in totals.items()}


def grn_line_cost(grn_line, grn=None, plan=None, landed_base=None):
    """
    What approving ``grn_line`` books, in the shape stored on the line::

        {'cost_basis', 'po_goods_amount', 'po_discount_amount', 'item_cost_adjustment_amount',
         'other_adjustment_amount', 'adjustment_breakdown', 'cost_exchange_rate',
         'landed_cost_base', 'stock_unit_cost', 'stock_value_base', 'clearing_amount_base'}

    Earlier approved, non-reversed receipts of the same PO line are what "already taken"
    means for the completing receipt.
    """
    from inventory_management.manage_material_recieve.models import (
        GoodsReceiptNoteLineItem, GoodsReceiptNoteStatus,
    )
    from inventory_management.manage_material_recieve.utils.grn_stock_posting_service import (
        GRNStockPostingService,
    )

    grn = grn or grn_line.grn
    po_line = grn_line.po_line_item
    po = grn.purchase_order
    plan = plan or po_cost_plan(po)
    plan_line = plan[po_line.pk]
    qty = grn_line.received_quantity or _ZERO

    prior_lines = list(
        GoodsReceiptNoteLineItem.objects.filter(
            po_line_item=po_line,
            grn__status=GoodsReceiptNoteStatus.APPROVED,
            grn__is_reversed=False,
            received_quantity__gt=0,
        ).exclude(pk=grn_line.pk).exclude(grn=grn)
    )
    prior_qty = sum((l.received_quantity or _ZERO for l in prior_lines), _ZERO)
    shares = _share(
        _components(plan_line['discount'], plan_line['adjustments']),
        qty, plan_line['ordered_quantity'], prior_qty,
        [_grn_line_components(l, plan_line) for l in prior_lines],
    )
    meta = [{k: v for k, v in adj.items() if k != 'amount'} for adj in plan_line['adjustments']]
    discount, adjustments = _expand(meta, shares)
    item_cost_adj, other_adj = breakdown_totals(adjustments)

    rate = po.exchange_rate or _ONE
    goods = q3(qty * plan_line['unit_price'])
    cost_base = q3((goods - discount + item_cost_adj) * rate)
    if landed_base is None:
        landed_base = GRNStockPostingService().compute_line_landed_base(grn_line, grn)
    if qty <= _ZERO:
        unit = _ZERO
    else:
        unit = q3((cost_base + landed_base) / qty)
    if unit < _ZERO:
        raise ValidationError(
            f'Line {grn_line.line_no}: the PO deductions allocated to this receipt make its '
            f'item cost negative. Review the PO adjustments marked as part of item cost.'
        )
    stock_value = q3(qty * unit)
    return {
        'cost_basis': COST_BASIS,
        'po_goods_amount': goods,
        'po_discount_amount': discount,
        'item_cost_adjustment_amount': item_cost_adj,
        'other_adjustment_amount': other_adj,
        'adjustment_breakdown': _json_rows(adjustments),
        'cost_exchange_rate': rate,
        'landed_cost_base': landed_base,
        'stock_unit_cost': unit,
        'stock_value_base': stock_value,
        # Unit cost is kept at 3 dp (the stock ledger's precision), so the rounding it causes
        # lives in the clearing leg, exactly as GRN vouchers always did.
        'clearing_amount_base': stock_value - landed_base,
    }


SNAPSHOT_FIELDS = (
    'cost_basis', 'po_goods_amount', 'po_discount_amount', 'item_cost_adjustment_amount',
    'other_adjustment_amount', 'adjustment_breakdown', 'cost_exchange_rate',
    'landed_cost_base', 'stock_unit_cost', 'stock_value_base', 'clearing_amount_base',
)


# ── What has already come off a receipt line (bills aside) ─────────────────────

LIVE_DEBIT_NOTE_STATUSES = ('DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'POSTED')


def grn_line_clearing_total(grn_line):
    """GR-IR the receipt line credited (base): its snapshot, or received × PO price × PO rate."""
    if grn_line.cost_basis:
        return q3(grn_line.clearing_amount_base)
    po_line = grn_line.po_line_item
    rate = po_line.purchase_order.exchange_rate or _ONE
    return q3((grn_line.received_quantity or _ZERO) * (po_line.unit_price or _ZERO) * rate)


def debit_note_relief(grn_line, exclude_debit_note_id=None):
    """
    Supplier debit notes against a receipt line::

        {'returned_qty'     : goods going back on any live return (they will never be billed),
         'posted_return_qty': of which already posted,
         'pending_return_qty': of which not yet posted,
         'posted_clearing'  : GR-IR already debited by posted debit notes (returns and price
                              adjustments; a note posted before the split existed debited its
                              whole value)}
    Scrap is an internal write-off: the supplier still bills those goods.
    """
    from procurement.purchase_debit_note.models import (
        DebitNoteReasonType, DebitNoteStatus, ProcurementDebitNoteLineItem,
    )
    lines = ProcurementDebitNoteLineItem.objects.filter(
        grn_line=grn_line, debit_note__status__in=LIVE_DEBIT_NOTE_STATUSES,
    ).exclude(debit_note__reason_type=DebitNoteReasonType.SCRAP).select_related('debit_note')
    if exclude_debit_note_id is not None:
        lines = lines.exclude(debit_note_id=exclude_debit_note_id)
    out = {'returned_qty': _ZERO, 'posted_return_qty': _ZERO, 'pending_return_qty': _ZERO,
           'posted_clearing': _ZERO}
    for line in lines:
        posted = line.debit_note.status == DebitNoteStatus.POSTED
        if line.debit_note.reason_type == DebitNoteReasonType.RETURN:
            qty = line.quantity or _ZERO
            out['returned_qty'] += qty
            out['posted_return_qty' if posted else 'pending_return_qty'] += qty
        if posted:
            out['posted_clearing'] += (
                line.clearing_amount_base if line.clearing_amount_base is not None else (line.line_total or _ZERO)
            )
    return out


def bill_line_expected(grn_line, billed_qty, exclude_bill_id=None, plan=None):
    """
    The PO-derived amounts a GOODS bill line for ``billed_qty`` of ``grn_line`` should carry::

        {'discount', 'adjustments': [...rows...], 'clearing_amount_base' (None = legacy formula)}

    Only POSTED bills count as "already billed" for the completing bill: a draft can still be
    rejected, and GR-IR must clear exactly once.
    """
    from procurement.vendor_bill.models import VendorBillLineItem, BillStatus, ChargeType

    po_line = grn_line.po_line_item
    plan = plan or po_cost_plan(po_line.purchase_order)
    plan_line = plan[po_line.pk]
    received = grn_line.received_quantity or _ZERO
    billed_qty = Decimal(billed_qty or 0)

    posted = VendorBillLineItem.objects.filter(
        grn_line=grn_line, charge_type=ChargeType.GOODS, vendor_bill__status=BillStatus.POSTED,
    )
    if exclude_bill_id is not None:
        posted = posted.exclude(vendor_bill_id=exclude_bill_id)
    posted = list(posted)
    prior_qty = sum((Decimal(l.billed_quantity or 0) for l in posted), _ZERO)

    grn_totals = _grn_line_components(grn_line, plan_line)
    prior = []
    for line in posted:
        if line.expected_breakdown:
            prior.append(_components(
                Decimal(str(line.expected_breakdown.get('discount') or 0)),
                _rows_from_json(line.expected_breakdown.get('adjustments')),
            ))
        else:
            prior.append({k: (q3(v * Decimal(line.billed_quantity or 0) / received) if received > _ZERO else _ZERO)
                          for k, v in grn_totals.items()})

    # Goods going back to the supplier are never billed: the bill shares what remains.
    relief = debit_note_relief(grn_line)
    billable = max(_ZERO, received - relief['returned_qty'])
    if received > _ZERO and billable < received:
        grn_totals = {k: q3(v * billable / received) for k, v in grn_totals.items()}
    shares = _share(grn_totals, billed_qty, billable, prior_qty, prior)
    meta = [{k: v for k, v in adj.items() if k != 'amount'} for adj in plan_line['adjustments']]
    discount, adjustments = _expand(meta, shares)

    clearing = None
    if grn_line.cost_basis:
        booked = grn_line.clearing_amount_base or _ZERO
        # GR-IR still open for the billable goods: less what posted debit notes relieved, less
        # the share a pending return will relieve when it posts (debit_note_service mirrors this).
        pending_share = q3(booked * relief['pending_return_qty'] / received) if received > _ZERO else _ZERO
        clearing_total = booked - relief['posted_clearing'] - pending_share
        if billable > _ZERO and prior_qty + billed_qty >= billable:
            taken = sum((l.clearing_amount_base if l.clearing_amount_base is not None
                         else q3(booked * Decimal(l.billed_quantity or 0) / received)
                         for l in posted), _ZERO)
            clearing = q3(clearing_total - taken)
        elif billable > _ZERO:
            clearing = q3(clearing_total * billed_qty / billable)
        else:
            clearing = _ZERO
    return {'discount': discount, 'adjustments': adjustments, 'clearing_amount_base': clearing}


def expected_json(expected):
    return {
        'discount': str(q3(expected['discount'])),
        'adjustments': _json_rows(expected['adjustments']),
    }
