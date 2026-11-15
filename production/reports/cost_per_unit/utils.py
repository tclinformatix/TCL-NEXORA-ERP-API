"""Cost per Unit — orders closed in the period: standard against actual unit cost, and why they differ."""
from django.core.exceptions import ValidationError

from ..base import (
    FMT_DATE, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseProductionReport, ZERO,
    breakdown_section, card, cards_section, chart, column, fmt_date, fmt_int, fmt_number, info_section,
    table_section,
)
from ..base.rows import COST_DIMENSIONS, cost_rows, pct, period_months, summarise_costs

DEFAULT_DIMENSION = 'item'

COLUMNS = [
    column('closed', 'Closed', FMT_DATE, width=0.8),
    column('order_no', 'Order', width=1.0, excel_width=20),
    column('item_name', 'Product', width=1.4, excel_width=28),
    column('received_quantity', 'Received', FMT_NUMBER, width=0.8),
    column('uom', 'UoM', width=0.5),
    column('std_unit_cost', 'Std Unit', FMT_MONEY, width=0.8),
    column('actual_unit_cost', 'Actual Unit', FMT_MONEY, width=0.8),
    column('std_value', 'Std Value', FMT_MONEY, width=0.9),
    column('usage_variance', 'Usage', FMT_MONEY, width=0.7),
    column('price_variance', 'Price', FMT_MONEY, width=0.7),
    column('conversion_variance', 'Conversion', FMT_MONEY, width=0.8),
    column('yield_variance', 'Yield', FMT_MONEY, width=0.7),
    column('total_variance', 'Total Var.', FMT_MONEY, width=0.8),
    column('actual_value', 'Actual Value', FMT_MONEY, width=0.9),
]


def cost_summary(rows):
    std = sum((r['std_value'] for r in rows), ZERO)
    variance = sum((r['total_variance'] for r in rows), ZERO)
    return {'orders': len(rows), 'std_value': std, 'actual_value': std + variance, 'total_variance': variance,
            'variance_percent': pct(variance, std)}


class CostPerUnitReport(BaseProductionReport):
    REPORT_NAME = 'Cost per Unit'
    SHEET_TITLE = 'Cost per Unit'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        dimension = (params.get('group_by') or DEFAULT_DIMENSION).strip().lower()
        if dimension not in COST_DIMENSIONS:
            raise ValidationError(f"'group_by' must be one of {list(COST_DIMENSIONS)}.")
        item = ctx.resolve_item(params, company)
        date_from, date_to = ctx.date_range(params, default_days=90)
        rows = cost_rows(company, date_from, date_to, item=item)
        label = COST_DIMENSIONS[dimension]
        groups = summarise_costs(rows, dimension, period_months(date_from, date_to))
        s = cost_summary(rows)
        group_columns = [column('label', label, width=1.6, excel_width=28),
                         column('orders', 'Orders', 'int', width=0.6)]
        if dimension != 'month':
            group_columns += [column('received_quantity', 'Received', FMT_NUMBER, width=0.8),
                              column('uom', 'UoM', width=0.5),
                              column('std_unit_cost', 'Std Unit', FMT_MONEY, width=0.8),
                              column('actual_unit_cost', 'Actual Unit', FMT_MONEY, width=0.8)]
        group_columns += [column('std_value', 'Std Value', FMT_MONEY, width=0.9),
                          column('total_variance', 'Variance', FMT_MONEY, width=0.8),
                          column('variance_percent', 'Var. %', FMT_PERCENT, width=0.6),
                          column('actual_value', 'Actual Value', FMT_MONEY, width=0.9)]
        sections = [
            cards_section([
                card('Standard Value', fmt_number(s['std_value']), color='primary', excel_sum='std_value'),
                card('Actual Value', fmt_number(s['actual_value']), color='success', excel_sum='actual_value'),
                card('Total Variance', fmt_number(s['total_variance']), color='danger', excel_sum='total_variance'),
                card('Orders Closed', fmt_int(s['orders']), color='info', fmt='int'),
            ]),
            info_section({
                'company': company.company_name,
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} (close date)',
                'grouped by': label,
                'actual cost': 'Main product at standard + the order\'s total variance (co-/by-products stay at '
                               'standard)',
                'variance': 'From the frozen cost sheet; positive = adverse',
            }),
            breakdown_section(
                header=f'By {label.lower()}', rows=groups, columns=group_columns,
                chart=chart('line' if dimension == 'month' else 'bar', 'label',
                            'total_variance' if dimension == 'month' else 'actual_value',
                            title='Variance by month' if dimension == 'month' else f'Actual value by {label.lower()}'),
                empty_text='No orders closed in this period.'),
            table_section(header='Closed orders', columns=COLUMNS, rows=rows,
                          totals={'std_value': 'sum', 'usage_variance': 'sum', 'price_variance': 'sum',
                                  'conversion_variance': 'sum', 'yield_variance': 'sum', 'total_variance': 'sum',
                                  'actual_value': 'sum'},
                          empty_text='No orders closed in this period.'),
        ]
        return {'company': company, 'sub_title': f'By {label.lower()} · {fmt_date(date_from)} – {fmt_date(date_to)}',
                'sections': sections}
