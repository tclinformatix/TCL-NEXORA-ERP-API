"""
BOM cost roll-up preview: what a batch should cost at today's material costs and work-center rates.

Per BOM node (the BOM itself and every sub-assembly it nests):
    material   = Σ components: a bought item's base quantity × its current unit cost (item_cost),
                 a producible one's cost as rolled up from its own BOM
    conversion = Σ routing operations: (setup hours + run hours/unit × output) × hourly rates,
                 or output × the rates when the work center charges per unit
    batch cost = material + conversion − by-product recovery (quantity × recovery value)
    the main product carries what co-products leave of it (their cost share on the BOM, or a share in
    proportion to quantity when Production Configuration says QUANTITY).

A preview only: production orders (Phase 6) cost at what is actually issued and logged.
"""
from decimal import ROUND_HALF_UP, Decimal

from production.bom.models import HUNDRED, OutputType
from production.bom.utils import item_cost
from production.bom.utils.bom_explosion import ZERO, base_quantity, output_base_quantity, q3, walk
from production.production_setup.models import CoProductCostMethod, ProductionAccountingConfig, RateBasis
from production.production_setup.utils.work_center_rates import rate_on

CENT = Decimal('0.01')


def money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def rollup(bom, quantity=None, on_date=None, max_levels=None):
    config = ProductionAccountingConfig.objects.filter(company_id=bom.company_id).first()
    method = config.co_product_cost_method if config else CoProductCostMethod.BOM_SHARE
    unit_costs, operations, warnings = {}, [], []

    def unit_cost_of(item):
        if item.pk not in unit_costs:
            unit_costs[item.pk] = item_cost.current_unit_cost(item)
        return unit_costs[item.pk]

    def node_cost(node, node_quantity, rows):
        material = ZERO
        for row in rows:
            sub = row.pop('_sub_cost', None)
            if sub is not None:
                cost, source = sub['main_cost'], 'bom'
                unit = cost / row['_base'] if row['_base'] else ZERO
            else:
                unit, source = unit_cost_of(row['_item'])
                cost = row['_base'] * unit
                if source == item_cost.NONE:
                    warnings.append(f'{row["name"]} has no cost yet (no stock, receipt or purchase price).')
            # unit_cost is for display; exact_unit_cost is what a production order freezes as its standard, so
            # issues at the stock's own moving average show no rounding price variance.
            row.update(unit_cost=money(unit), exact_unit_cost=Decimal(unit).quantize(Decimal('0.000001')),
                       cost=money(cost), cost_source=source)
            material += cost

        output_base = output_base_quantity(node, node_quantity)
        conversion = {'labour': ZERO, 'machine': ZERO, 'overhead': ZERO}
        if node.routing_id:
            for op in node.routing.operations.select_related('work_center').order_by('sequence'):
                hours = op.setup_hours + op.run_hours_per_unit * output_base
                rate = rate_on(op.work_center, on_date)
                if rate is None:
                    warnings.append(f'{op.work_center.name} has no rate on {on_date or "today"}; '
                                    f'operation {op.sequence} {op.name} is costed at zero.')
                    parts = dict.fromkeys(conversion, ZERO)
                else:
                    driver = hours if rate.rate_basis == RateBasis.PER_HOUR else output_base
                    parts = {'labour': driver * rate.labour_rate, 'machine': driver * rate.machine_rate,
                             'overhead': driver * rate.overhead_rate}
                for key, value in parts.items():
                    conversion[key] += value
                operations.append({
                    'bom': node.code, 'item': node.item.name, 'sequence': op.sequence, 'name': op.name,
                    'work_center': op.work_center.name, 'hours': q3(hours),
                    'rate_basis': rate.rate_basis if rate else None,
                    **{k: money(v) for k, v in parts.items()}, 'total': money(sum(parts.values(), ZERO))})

        factor = node_quantity / node.output_quantity
        outputs, recovery = [], ZERO
        co_rows = []
        for out in node.outputs.select_related('item', 'uom').order_by('position'):
            out_quantity = out.quantity * factor
            entry = {'item': str(out.item_id), 'name': out.item.name, 'output_type': out.output_type,
                     'quantity': q3(out_quantity), 'uom_symbol': out.uom.symbol,
                     '_base': base_quantity(out.item, out_quantity, out.uom)}
            if out.output_type == OutputType.BY_PRODUCT:
                value = out_quantity * out.recovery_unit_value
                recovery += value
                entry.update(cost=money(value), unit_cost=money(out.recovery_unit_value))
            else:
                entry['cost_share_percent'] = out.cost_share_percent
                co_rows.append(entry)
            outputs.append(entry)

        conversion_total = sum(conversion.values(), ZERO)
        batch_cost = material + conversion_total - recovery
        if batch_cost < 0:
            warnings.append(f'By-product recovery on {node.code} exceeds its cost; the batch is costed at zero.')
            batch_cost = ZERO

        if method == CoProductCostMethod.QUANTITY and co_rows:
            total_quantity = output_base + sum((e['_base'] for e in co_rows), ZERO)
            shares = {id(e): e['_base'] / total_quantity * HUNDRED for e in co_rows}
            main_share = output_base / total_quantity * HUNDRED
        else:
            shares = {id(e): e['cost_share_percent'] for e in co_rows}
            main_share = HUNDRED - sum(shares.values(), ZERO)
        for entry in co_rows:
            share = shares[id(entry)]
            cost = batch_cost * share / HUNDRED
            entry.update(cost_share_percent=share.quantize(Decimal('0.001')), cost=money(cost),
                         unit_cost=money(cost / entry['_base']) if entry['_base'] else ZERO)
        for entry in outputs:
            entry.pop('_base', None)

        main_cost = batch_cost * main_share / HUNDRED
        return {
            'material': material, 'conversion': conversion, 'recovery': recovery, 'batch_cost': batch_cost,
            'main_share': main_share, 'main_cost': main_cost, 'output_base': output_base, 'outputs': outputs,
        }

    rows, root = walk(bom, quantity, on_date, node_cost=node_cost, max_levels=max_levels)
    rows = [{k: v for k, v in row.items() if not k.startswith('_')} for row in rows]
    conversion_total = sum(root['conversion'].values(), ZERO)
    return {
        'bom': {'id': str(bom.pk), 'code': bom.code, 'version': bom.version, 'item': bom.item.name},
        'quantity': q3(Decimal(str(bom.output_quantity if quantity in (None, '') else quantity))),
        'uom_symbol': bom.output_uom.symbol,
        'base_quantity': q3(root['output_base']), 'base_uom_symbol': bom.item.base_uom.symbol,
        'co_product_cost_method': method,
        'rows': rows,
        'operations': operations,
        'outputs': root['outputs'],
        'totals': {
            'material': money(root['material']),
            'labour': money(root['conversion']['labour']),
            'machine': money(root['conversion']['machine']),
            'overhead': money(root['conversion']['overhead']),
            'conversion': money(conversion_total),
            'by_product_recovery': money(root['recovery']),
            'batch_cost': money(root['batch_cost']),
            'main_cost_share_percent': root['main_share'].quantize(Decimal('0.001')),
            'main_cost': money(root['main_cost']),
            'unit_cost': money(root['main_cost'] / root['output_base']) if root['output_base'] else ZERO,
        },
        'warnings': list(dict.fromkeys(warnings)),
    }
