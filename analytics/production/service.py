"""
The Production tab: what came off the line, what it cost against standard, how much of the plan was
yielded, what is still in WIP and how busy the work centers were.

Every figure is one the production reports already produce, read through the same row functions
(``production.reports.base.rows``) so the tab and the report behind each widget cannot disagree:

  * output at standard     -- ``output_rows`` (Production Output)
  * value yield            -- ``yield_rows`` + ``yield_summary`` (Yield)
  * variance, unit cost    -- ``cost_rows`` + ``cost_summary`` (Cost per Unit)
  * WIP                    -- ``wip_rows`` (WIP Balance, documents side)
  * utilisation            -- ``utilisation_rows`` + ``utilisation_summary`` (Work-Center Utilisation)

One company at a time (the sales tab's rule): costs are in a company's base currency and on its ledger.
Amounts are decimal strings (``analytics.core.money``).
"""
from collections import OrderedDict
from datetime import timedelta

from analytics.core.cache import DOMAIN_LEDGER, DOMAIN_PRODUCTION, TTL_SERIES, TTL_TODAY
from analytics.core.money import ZERO, money
from analytics.core.provider import AIMetric, register
from analytics.sales.service import SalesBase

FEATURE = 'production-reports'
TOP_N = 8
DOMAINS = (DOMAIN_PRODUCTION, DOMAIN_LEDGER)


def _pct(value):
    return str(value) if value is not None else None


class ProductionBase(SalesBase):
    """The sales tab's scope, window and envelope, gated on the production report hub instead."""

    requires = ((FEATURE, 'view'),)
    cache_domains = DOMAINS

    def company(self):
        company, guard = super().company()
        if guard is not None:
            if guard.get('needs_company'):
                guard['reason'] = 'Production costs are in each company\'s own currency and ledger. Choose a company.'
            elif not self.context.company_ids:
                guard['reason'] = 'No company is in your scope, so there is no production to show.'
        return company, guard


@register
class ProductionSummary(ProductionBase):
    key = 'production.summary'
    cache_ttl = TTL_TODAY

    ai_summary = ('Production for the period -- output at standard, value yield of the orders completed, the '
                  'variance on the orders closed, WIP at the period end and work-center utilisation.')
    ai_metrics = (
        AIMetric('output_value', unit='currency'), AIMetric('value_yield_percent', unit='percent'),
        AIMetric('total_variance', unit='currency'), AIMetric('wip_value', unit='currency'),
        AIMetric('utilisation_percent', unit='percent'),
    )

    def build(self):
        return self.guarded(self._summary)

    @staticmethod
    def _summary(company, start, end):
        from production.reports.base.rows import cost_rows, output_rows, utilisation_rows, wip_rows, yield_rows
        from production.reports.cost_per_unit.utils import cost_summary
        from production.reports.production_yield.utils import yield_summary
        from production.reports.work_center_utilisation.utils import utilisation_summary
        output = output_rows(company, start, end)
        y = yield_summary(yield_rows(company, start, end))
        c = cost_summary(cost_rows(company, start, end))
        wip = wip_rows(company, end)
        u = utilisation_summary(utilisation_rows(company, start, end))
        return {
            'output_value': money(sum((r['value'] for r in output), ZERO)),
            'main_output_value': money(sum((r['value'] for r in output if r['role_code'] == 'MAIN'), ZERO)),
            'receipts': len({r['receipt_no'] for r in output}),
            'orders_completed': y['orders'], 'below_plan': y['below_plan'],
            'value_yield_percent': _pct(y['value_yield_percent']),
            'orders_closed': c['orders'], 'std_value': money(c['std_value']),
            'total_variance': money(c['total_variance']), 'variance_percent': _pct(c['variance_percent']),
            'wip_value': money(sum((r['wip'] for r in wip), ZERO)), 'wip_orders': len(wip),
            'used_hours': money(u['used_hours']), 'available_hours': money(u['available_hours']),
            'utilisation_percent': _pct(u['utilisation_percent']),
        }


@register
class ProductionSeries(ProductionBase):
    key = 'production.series'
    cache_ttl = TTL_SERIES

    ai_summary = ('Production per month, oldest first: output at standard (posted receipts) and the variance '
                  'on the orders closed that month.')

    def build(self):
        return self.guarded(self._series)

    @staticmethod
    def _series(company, start, end):
        from production.reports.base.rows import cost_rows, output_rows
        buckets, cursor = OrderedDict(), start.replace(day=1)
        while cursor <= end:
            buckets[cursor.isoformat()] = {'output': ZERO, 'variance': ZERO}
            cursor = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
        for r in output_rows(company, start, end):
            month = r['date'].replace(day=1).isoformat()
            buckets.setdefault(month, {'output': ZERO, 'variance': ZERO})['output'] += r['value']
        for r in cost_rows(company, start, end):
            month = r['closed'].replace(day=1).isoformat()
            buckets.setdefault(month, {'output': ZERO, 'variance': ZERO})['variance'] += r['total_variance']
        return {'buckets': [{'month': m, 'output': money(b['output']), 'variance': money(b['variance'])}
                            for m, b in sorted(buckets.items())],
                'basis': 'Output = posted receipts at standard, by receipt date; variance = orders closed, by '
                         'close date.'}


@register
class ProductionItems(ProductionBase):
    key = 'production.items'
    cache_ttl = TTL_SERIES

    ai_summary = ('The products made in the period, by output value: quantity, standard against actual cost per '
                  'unit of the orders closed, and yield of the orders completed.')
    ai_list_field = 'items'

    def build(self):
        return self.guarded(self._items)

    @staticmethod
    def _items(company, start, end):
        from production.reports.base.rows import (
            cost_rows, output_rows, summarise_costs, yield_by_item, yield_rows,
        )
        items = OrderedDict()
        for r in output_rows(company, start, end, role='MAIN'):
            row = items.setdefault(r['item_id'], {'item_id': r['item_id'], 'item_name': r['item_name'],
                                                  'uom': r['uom'], 'quantity': ZERO, 'value': ZERO})
            row['quantity'] += r['quantity']
            row['value'] += r['value']
        costs = cost_rows(company, start, end)
        cost_by_item = {g['key']: g for g in summarise_costs(costs, 'item')}
        yields = {g['key']: g for g in yield_by_item(yield_rows(company, start, end))}
        ranked = sorted(items.values(), key=lambda r: -r['value'])
        grand = sum((r['value'] for r in ranked), ZERO)
        result = []
        for r in ranked[:TOP_N]:
            cost, yld = cost_by_item.get(r['item_id'], {}), yields.get(r['item_id'], {})
            result.append({
                'item_id': r['item_id'], 'item_name': r['item_name'], 'uom': r['uom'],
                'quantity': str(r['quantity']), 'output_value': money(r['value']),
                'share': str((r['value'] / grand * 100).quantize(ZERO)) if grand else None,
                'std_unit_cost': money(cost.get('std_unit_cost')) if cost.get('std_unit_cost') is not None else None,
                'actual_unit_cost': money(cost.get('actual_unit_cost'))
                if cost.get('actual_unit_cost') is not None else None,
                'variance': money(cost.get('total_variance')) if cost else None,
                'yield_percent': _pct(yld.get('yield_percent')),
            })
        return {'items': result, 'item_count': len(ranked), 'output_value': money(grand)}


@register
class ProductionWorkCenters(ProductionBase):
    key = 'production.work_centers'
    cache_ttl = TTL_SERIES

    ai_summary = 'Each work center\'s hours used against hours available in the period, busiest first.'
    ai_list_field = 'work_centers'

    def build(self):
        return self.guarded(self._work_centers)

    @staticmethod
    def _work_centers(company, start, end):
        from production.reports.base.rows import utilisation_rows
        from production.reports.work_center_utilisation.utils import utilisation_summary
        rows = utilisation_rows(company, start, end)
        s = utilisation_summary(rows)
        rows.sort(key=lambda r: (-(r['utilisation_percent'] or 0), r['code']))
        return {
            'work_centers': [{'id': r['id'], 'code': r['code'], 'name': r['name'], 'kind': r['kind'],
                              'used_hours': money(r['used_hours']), 'available_hours': money(r['available_hours']),
                              'utilisation_percent': _pct(r['utilisation_percent']),
                              'hours_from_output': r['hours_from_output'], 'working_days': r['working_days']}
                             for r in rows[:TOP_N]],
            'work_center_count': len(rows), 'used_hours': money(s['used_hours']),
            'available_hours': money(s['available_hours']), 'utilisation_percent': _pct(s['utilisation_percent']),
        }
