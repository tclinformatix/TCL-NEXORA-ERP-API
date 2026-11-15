"""Production Order Register — every order planned to start in the period."""
from collections import Counter

from ..base import (
    FMT_DATE, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseProductionReport, ZERO,
    breakdown_section, card, cards_section, chart, column, fmt_date, fmt_int, fmt_number, info_section,
    table_section,
)
from ..base.rows import order_register_rows

COLUMNS = [
    column('planned_start', 'Planned Start', FMT_DATE, width=0.8),
    column('order_no', 'Order No', width=1.1, excel_width=20),
    column('item_name', 'Product', width=1.6, excel_width=30),
    column('quantity', 'Planned', FMT_NUMBER, width=0.8),
    column('received_quantity', 'Received', FMT_NUMBER, width=0.8),
    column('uom', 'UoM', width=0.5),
    column('yield_percent', 'Yield %', FMT_PERCENT, width=0.6),
    column('std_unit_cost', 'Std Unit Cost', FMT_MONEY, width=0.8),
    column('std_value', 'Std Value', FMT_MONEY, width=0.9),
    column('status', 'Status', width=0.8),
    column('source', 'Source', width=0.8),
    column('reference', 'Sales Order / Project', width=1.1, excel_width=24),
]


class ProductionOrderRegisterReport(BaseProductionReport):
    REPORT_NAME = 'Production Order Register'
    SHEET_TITLE = 'Order Register'

    def build(self, params):
        from production.production_order.models import OrderSource, OrderStatus
        ctx = self.ctx
        company = ctx.resolve_company(params)
        item = ctx.resolve_item(params, company)
        warehouse = ctx.resolve_warehouse(params, company)
        status = ctx.choice_param(params, 'order_status', OrderStatus.values)
        source = ctx.choice_param(params, 'order_source', OrderSource.values)
        date_from, date_to = ctx.date_range(params, default_days=90)
        rows = order_register_rows(company, date_from, date_to, item=item, warehouse=warehouse, status=status,
                                   source=source)
        labels = dict(OrderStatus.choices)
        counts = Counter(r['status_code'] for r in rows)
        values = Counter()
        for r in rows:
            values[r['status_code']] += r['std_value']
        by_status = [{'label': labels[code], 'orders': counts[code], 'std_value': values[code]}
                     for code in OrderStatus.values if counts[code]]
        open_count = sum(counts[c] for c in ('APPROVED', 'RELEASED', 'IN_PROGRESS'))
        std_value = sum((r['std_value'] for r in rows), ZERO)
        sections = [
            cards_section([
                card('Orders', fmt_int(len(rows)), color='primary', fmt='int'),
                card('Standard Value (live)', fmt_number(std_value), color='success', excel_sum='std_value'),
                card('Open (approved / in progress)', fmt_int(open_count), color='warning', fmt='int'),
                card('Completed / Closed', fmt_int(counts['COMPLETED'] + counts['CLOSED']), color='info', fmt='int'),
            ]),
            info_section({
                'company': company.company_name,
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} (planned start)',
                'product': item.name if item else 'All',
                'plant store': warehouse.name if warehouse else 'All',
                'standard value': 'Planned quantity × the unit cost frozen at release; drafts and cancelled orders '
                                  'count nil',
            }),
            breakdown_section(
                header='Orders by status', rows=by_status,
                columns=[column('label', 'Status', width=1.6), column('orders', 'Orders', 'int', width=0.7),
                         column('std_value', 'Std Value', FMT_MONEY, width=1.0)],
                chart=chart('donut', 'label', 'orders', title='By status'), share_column='orders',
                empty_text='No production orders planned in this period.'),
            table_section(header='Orders', columns=COLUMNS, rows=rows, totals={'std_value': 'sum'},
                          empty_text='No production orders planned in this period.'),
        ]
        return {'company': company, 'sub_title': f'{fmt_date(date_from)} – {fmt_date(date_to)}',
                'sections': sections}
