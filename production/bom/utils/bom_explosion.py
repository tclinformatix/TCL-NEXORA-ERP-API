"""
BOM explosion: every component a quantity of a BOM's output needs, level by level.

A producible component is made from its own BOM (``bom_for(item)``: the default family's version in
force, else the latest one in force), so the explosion recurses into it. A component that appears
inside its own ancestry is a cycle and is refused, naming the path.

``walk`` does the work for both ``explode`` (quantities) and ``cost_rollup.rollup`` (quantities and
cost): it returns one flat row per component in display order, each with ``level`` and ``parent``,
which is what the FE tree table renders.
"""
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db.models import Q
from django.utils import timezone

from production.bom.models import HUNDRED, BillOfMaterial, BOMStatus

ZERO = Decimal('0')
ONE = Decimal('1')
QTY = Decimal('0.001')
MAX_DEPTH = 20


def q3(value):
    return Decimal(value).quantize(QTY, rounding=ROUND_HALF_UP)


def bom_for(item, on_date=None):
    """The BOM production would use for ``item`` on ``on_date``.

    A version stays in force until its successor starts, so a SUPERSEDED version still counts on dates
    before the approved next version's ``valid_from`` (and for back-dated costing). Archiving a family's
    current version takes the whole family out.
    """
    on_date = on_date or timezone.localdate()
    live = (BOMStatus.APPROVED, BOMStatus.SUPERSEDED)
    in_force = Q(status=BOMStatus.APPROVED) | Q(
        status=BOMStatus.SUPERSEDED, next_version__status__in=live, next_version__valid_from__gt=on_date)
    return (BillOfMaterial.objects
            .filter(in_force, company_id=item.company_id, item=item, valid_from__lte=on_date)
            .select_related('item', 'output_uom', 'routing')
            .order_by('-is_default', '-valid_from', '-version').first())


def base_quantity(item, quantity, uom):
    from inventory_management.stock_management.utils.uom_resolver import to_base_quantity
    return to_base_quantity(item, quantity, uom)


def output_base_quantity(bom, quantity):
    return base_quantity(bom.item, quantity, bom.output_uom)


def walk(bom, quantity=None, on_date=None, node_cost=None, max_levels=None):
    """
    Flat explosion rows for ``quantity`` (in the BOM's output unit; default its output quantity).

    ``node_cost(bom, quantity, rows_of_this_node)`` — when given — is called once per BOM node after
    its components, and returns the cost of that node's main product; a producible component's row then
    carries that cost (``cost_source='bom'``). Without it, rows carry quantities only.
    """
    on_date = on_date or timezone.localdate()
    quantity = Decimal(str(bom.output_quantity if quantity in (None, '') else quantity))
    if quantity <= 0:
        raise ValidationError('Quantity must be greater than zero.')
    rows = []
    root_cost = _walk(bom, quantity, on_date, node_cost, max_levels, rows, path=(bom.item_id,),
                      names=(bom.item.name,), level=0, parent=None)
    return rows, root_cost


def _walk(bom, quantity, on_date, node_cost, max_levels, rows, path, names, level, parent):
    if level >= MAX_DEPTH:
        raise ValidationError(f'The BOM nests more than {MAX_DEPTH} levels deep: {" → ".join(names)}.')
    factor = quantity / bom.output_quantity
    node_rows = []
    components = bom.components.select_related('item', 'uom', 'item__base_uom').order_by('position')
    for index, component in enumerate(components):
        item = component.item
        if item.pk in path:
            raise ValidationError(
                f'{item.name} is used inside its own BOM: {" → ".join(names + (item.name,))}.')
        net = component.quantity * factor
        gross = net * (ONE + component.scrap_percent / HUNDRED)
        base = base_quantity(item, gross, component.uom)
        row_id = f'{parent or "root"}.{index}'
        row = {
            'id': row_id, 'parent': parent, 'level': level, 'name': item.name,
            'item': str(item.pk), 'item_sku': item.sku, 'is_producible': item.is_producible,
            'net_quantity': q3(net), 'quantity': q3(gross), 'uom_symbol': component.uom.symbol,
            'base_quantity': q3(base), 'base_uom_symbol': item.base_uom.symbol,
            'scrap_percent': component.scrap_percent, 'issue_method': component.issue_method,
            'operation_sequence': component.operation_sequence,
            'has_children': False, 'sub_bom': None, 'missing_bom': False,
            '_base': base, '_item': item,
        }
        rows.append(row)
        node_rows.append(row)
        sub = bom_for(item, on_date) if item.is_producible else None
        if sub is None:
            row['missing_bom'] = item.is_producible
            continue
        row['sub_bom'] = {'id': str(sub.pk), 'code': sub.code, 'version': sub.version}
        row['has_children'] = sub.components.exists()
        # Past ``max_levels`` the sub-assembly is still walked (for its cost), its rows just aren't shown.
        shown = max_levels is None or level + 1 < max_levels
        sub_quantity = base / (output_base_quantity(sub, ONE) or ONE)
        row['_sub_cost'] = _walk(sub, sub_quantity, on_date, node_cost, max_levels, rows if shown else [],
                                 path + (item.pk,), names + (item.name,), level + 1, row_id)
    return node_cost(bom, quantity, node_rows) if node_cost else None


def _public(row):
    return {k: v for k, v in row.items() if not k.startswith('_')}


def explode(bom, quantity=None, on_date=None, max_levels=None):
    """What ``quantity`` of the BOM's output needs, every level down (or ``max_levels`` levels)."""
    rows, _ = walk(bom, quantity, on_date, max_levels=max_levels)
    leaves = {}
    for row in rows:
        if row['sub_bom'] is None:
            entry = leaves.setdefault(row['item'], {
                'item': row['item'], 'item_sku': row['item_sku'], 'name': row['name'],
                'base_uom_symbol': row['base_uom_symbol'], 'base_quantity': ZERO})
            entry['base_quantity'] += row['_base']
    for entry in leaves.values():
        entry['base_quantity'] = q3(entry['base_quantity'])
    return {
        'bom': {'id': str(bom.pk), 'code': bom.code, 'version': bom.version, 'item': bom.item.name},
        'quantity': q3(Decimal(str(bom.output_quantity if quantity in (None, '') else quantity))),
        'uom_symbol': bom.output_uom.symbol,
        'rows': [_public(r) for r in rows],
        # Raw materials to buy or issue, summed across levels (the input MRP nets in Phase 6).
        'requirements': sorted(leaves.values(), key=lambda e: e['name']),
    }


def check_structure(bom, on_date=None):
    """Raise on a cycle; return the producible components that have no approved BOM yet."""
    rows, _ = walk(bom, None, on_date)
    return sorted({row['name'] for row in rows if row['missing_bom']})

