"""
B1 — Stock Summary (Opening → Closing).

The core inventory report: for every item, what was held at the start of the
period, what came in, what went out, and what is held at the end — with the
reconciliation stated on the face of the report:

    Opening + Receipts − Issues + Transfers In − Transfers Out + Other = Closing

Everything is read from the immutable stock ledger, so the closing figure here
is derived from movements and can be tied back to the Stock on Hand report.
"""

from django.db.models import Count, Q, Sum, Value
from django.db.models.functions import Coalesce

from inventory_management.models import Item
from inventory_management.stock_management.models import InventoryStockLedger, StockMovementType

from ..base import (
    FMT_MONEY, FMT_NUMBER, BaseInventoryReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, note_section,
    table_section, to_decimal,
)
from .movement_groups import (
    GROUP_LABELS, ISSUES, RECEIPTS, TRANSFER_IN, TRANSFER_OUT,
    group_of, signed_quantity, signed_value,
)

MOVEMENT_LABELS = dict(StockMovementType.choices)

CLOSING_QTY_FORMULA = ('={opening_qty}+{receipts_qty}-{issues_qty}'
                       '+{transfer_in_qty}-{transfer_out_qty}+{other_qty}')
CLOSING_VALUE_FORMULA = '={opening_value}+{value_in}-{value_out}'

DETAIL_COLUMNS = [
    column('item_name', 'Item', width=2.0, excel_width=30),
    column('sku', 'SKU', width=1.0, excel_width=16),
    column('uom', 'UoM', width=0.5, align='center', excel_width=8),
    column('opening_qty', 'Opening Qty', FMT_NUMBER, width=1.0),
    column('receipts_qty', 'Receipts', FMT_NUMBER, width=1.0),
    column('issues_qty', 'Issues', FMT_NUMBER, width=1.0),
    column('transfer_in_qty', 'Transfer In', FMT_NUMBER, width=1.0),
    column('transfer_out_qty', 'Transfer Out', FMT_NUMBER, width=1.0),
    column('other_qty', 'Adj. & QC ±', FMT_NUMBER, width=1.0),
    column('closing_qty', 'Closing Qty', FMT_NUMBER, width=1.0, formula=CLOSING_QTY_FORMULA),
    column('opening_value', 'Opening Value', FMT_MONEY, width=1.2),
    column('value_in', 'Value In', FMT_MONEY, width=1.1),
    column('value_out', 'Value Out', FMT_MONEY, width=1.1),
    column('closing_value', 'Closing Value', FMT_MONEY, width=1.2, formula=CLOSING_VALUE_FORMULA),
]


def _blank_bucket():
    return {
        'opening_qty': ZERO, 'opening_value': ZERO,
        'receipts_qty': ZERO, 'issues_qty': ZERO,
        'transfer_in_qty': ZERO, 'transfer_out_qty': ZERO, 'other_qty': ZERO,
        'value_in': ZERO, 'value_out': ZERO,
    }


class StockSummaryReport(BaseInventoryReport):

    REPORT_NAME = 'Stock Summary'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Stock Summary'

    # ── ledger scoping ──────────────────────────────────────────────────────
    def _base_queryset(self, params, company):
        queryset = InventoryStockLedger.objects.filter(company=company)
        # Project narrows which warehouses are even eligible; no warehouse
        # picked under a project reports on every warehouse of that project.
        project = self.ctx.resolve_project(params, company)
        warehouse = self.ctx.resolve_warehouse(params, company, project=project)
        if warehouse:
            queryset = queryset.filter(warehouse=warehouse)
        elif project:
            queryset = queryset.filter(warehouse__project=project)
        category = self.ctx.resolve_category(params, company)
        if category:
            queryset = queryset.filter(item__sub_category__category=category)
        search = (params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(item__name__icontains=search) | Q(item__sku__icontains=search))
        return queryset, project, warehouse, category

    # ── opening position (everything before the window) ─────────────────────
    @staticmethod
    def _opening(queryset, date_from):
        rows = (queryset.filter(date__lt=date_from)
                .values('item_id', 'movement_type')
                .annotate(quantity_in=Coalesce(Sum('quantity_in'), Value(ZERO)),
                          quantity_out=Coalesce(Sum('quantity_out'), Value(ZERO)),
                          total_cost=Coalesce(Sum('total_cost'), Value(ZERO))))
        opening = {}
        for row in rows:
            bucket = opening.setdefault(row['item_id'], {'qty': ZERO, 'value': ZERO})
            bucket['qty'] += to_decimal(signed_quantity(row))
            bucket['value'] += to_decimal(signed_value(row))
        return opening

    # ── in-period movement, bucketed by group ───────────────────────────────
    @staticmethod
    def _period(queryset, date_from, date_to):
        rows = (queryset.filter(date__gte=date_from, date__lte=date_to)
                .values('item_id', 'movement_type')
                .annotate(quantity_in=Coalesce(Sum('quantity_in'), Value(ZERO)),
                          quantity_out=Coalesce(Sum('quantity_out'), Value(ZERO)),
                          total_cost=Coalesce(Sum('total_cost'), Value(ZERO))))
        period = {}
        for row in rows:
            bucket = period.setdefault(row['item_id'], _blank_bucket())
            group, _sign = group_of(row['movement_type'])
            # `quantity` is already signed (in − out), so a reversal of a receipt
            # arrives negative and reduces its group without any extra handling.
            quantity = to_decimal(signed_quantity(row))
            value = to_decimal(signed_value(row))

            if group == RECEIPTS:
                bucket['receipts_qty'] += quantity
            elif group == ISSUES:
                # Stated as a positive outflow; an issue reversal reduces it.
                bucket['issues_qty'] += -quantity
            elif group == TRANSFER_IN:
                bucket['transfer_in_qty'] += quantity
            elif group == TRANSFER_OUT:
                bucket['transfer_out_qty'] += -quantity
            else:
                bucket['other_qty'] += quantity

            if value >= 0:
                bucket['value_in'] += value
            else:
                bucket['value_out'] += -value
        return period

    # ── movement-type breakdown ─────────────────────────────────────────────
    @staticmethod
    def _by_movement_type(queryset, date_from, date_to):
        rows = (queryset.filter(date__gte=date_from, date__lte=date_to)
                .values('movement_type')
                .annotate(entries=Count('id'),
                          quantity_in=Coalesce(Sum('quantity_in'), Value(ZERO)),
                          quantity_out=Coalesce(Sum('quantity_out'), Value(ZERO)),
                          total_cost=Coalesce(Sum('total_cost'), Value(ZERO)))
                .order_by('-total_cost'))
        return [{
            'movement_type': MOVEMENT_LABELS.get(row['movement_type'], row['movement_type']),
            'group': GROUP_LABELS[group_of(row['movement_type'])[0]],
            'quantity_in': row['quantity_in'] or ZERO,
            'quantity_out': row['quantity_out'] or ZERO,
            'value': row['total_cost'] or ZERO,
        } for row in rows]

    @staticmethod
    def _by_warehouse(queryset, date_from, date_to):
        rows = (queryset.filter(date__gte=date_from, date__lte=date_to)
                .values('warehouse__name')
                .annotate(quantity_in=Coalesce(Sum('quantity_in'), Value(ZERO)),
                          quantity_out=Coalesce(Sum('quantity_out'), Value(ZERO)),
                          value=Coalesce(Sum('total_cost'), Value(ZERO)))
                .order_by('-value'))
        return [{
            'warehouse': row['warehouse__name'] or '—',
            'quantity_in': row['quantity_in'] or ZERO,
            'quantity_out': row['quantity_out'] or ZERO,
            'value': row['value'] or ZERO,
        } for row in rows]

    # ── assembly ────────────────────────────────────────────────────────────
    def build(self, params):
        company = self.ctx.resolve_company(params)
        queryset, project, warehouse, category = self._base_queryset(params, company)
        date_from, date_to = self.ctx.date_range(params, default_days=30)

        opening = self._opening(queryset, date_from)
        period = self._period(queryset, date_from, date_to)

        item_ids = set(opening) | set(period)
        items = {item.id: item for item in
                 Item.objects.filter(id__in=item_ids).select_related('base_uom')}

        rows = []
        for item_id in item_ids:
            item = items.get(item_id)
            if not item:
                continue
            head = opening.get(item_id, {'qty': ZERO, 'value': ZERO})
            body = period.get(item_id, _blank_bucket())
            closing_qty = (head['qty'] + body['receipts_qty'] - body['issues_qty']
                           + body['transfer_in_qty'] - body['transfer_out_qty']
                           + body['other_qty'])
            closing_value = head['value'] + body['value_in'] - body['value_out']
            rows.append({
                'item_name': item.name,
                'sku': item.sku,
                'uom': getattr(item.base_uom, 'symbol', '') or '',
                'opening_qty': head['qty'],
                'opening_value': head['value'],
                **{key: body[key] for key in
                   ('receipts_qty', 'issues_qty', 'transfer_in_qty',
                    'transfer_out_qty', 'other_qty', 'value_in', 'value_out')},
                'closing_qty': closing_qty,
                'closing_value': closing_value,
            })

        # Items with real activity first; dormant carry-forward lines after.
        rows.sort(key=lambda row: (
            -abs(to_decimal(row['value_in']) + to_decimal(row['value_out'])), row['item_name']))

        opening_value = sum((to_decimal(row['opening_value']) for row in rows), ZERO)
        value_in = sum((to_decimal(row['value_in']) for row in rows), ZERO)
        value_out = sum((to_decimal(row['value_out']) for row in rows), ZERO)
        closing_value = opening_value + value_in - value_out

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'project': project.project_name if project else 'All Projects',
            'warehouse': warehouse.name if warehouse else (
                f'All Warehouses — {project.project_name}' if project else 'All Warehouses'),
            'item_category': category.name if category else 'All Categories',
            'item_search': (params.get('search') or '').strip() or '—',
            'items_reported': fmt_int(len(rows)),
            'opening_value': fmt_number(opening_value),
            'closing_value': fmt_number(closing_value),
        }

        sections = [
            cards_section([
                card('Opening Value', fmt_number(opening_value), color='muted',
                     excel_sum='opening_value'),
                card('Value In', fmt_number(value_in), color='success', excel_sum='value_in'),
                card('Value Out', fmt_number(value_out), color='danger', excel_sum='value_out'),
                card('Closing Value', fmt_number(closing_value), color='primary',
                     excel_sum='closing_value'),
            ], header='Period Movement Summary'),
            info_section(info),
            breakdown_section(
                header='Movement by Type',
                rows=self._by_movement_type(queryset, date_from, date_to),
                columns=[
                    column('movement_type', 'Movement Type', width=2.0, excel_width=34),
                    column('group', 'Rolls Up To', width=1.2, excel_width=20),
                    column('quantity_in', 'Qty In', FMT_NUMBER, width=1.0),
                    column('quantity_out', 'Qty Out', FMT_NUMBER, width=1.0),
                    column('value', 'Value Moved', FMT_MONEY, width=1.2),
                ],
                chart=chart('bar', 'movement_type', 'value', title='Value Moved by Type'),
                share_column='value',
                totals={'quantity_in': 'sum', 'quantity_out': 'sum', 'value': 'sum'},
            ),
            breakdown_section(
                header='Movement by Warehouse',
                rows=self._by_warehouse(queryset, date_from, date_to),
                columns=[
                    column('warehouse', 'Warehouse', width=1.8, excel_width=26),
                    column('quantity_in', 'Qty In', FMT_NUMBER, width=1.0),
                    column('quantity_out', 'Qty Out', FMT_NUMBER, width=1.0),
                    column('value', 'Value Moved', FMT_MONEY, width=1.2),
                ],
                chart=chart('bar', 'warehouse', 'value', title='Value Moved by Warehouse'),
                share_column='value',
                totals={'quantity_in': 'sum', 'quantity_out': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Stock Summary — Opening, Movement and Closing by Item',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={key: 'sum' for key in
                        ('opening_qty', 'receipts_qty', 'issues_qty', 'transfer_in_qty',
                         'transfer_out_qty', 'other_qty', 'closing_qty',
                         'opening_value', 'value_in', 'value_out', 'closing_value')},
                empty_text='No stock movement in the selected period.',
            ),
            note_section(
                'Closing Qty = Opening + Receipts − Issues + Transfers In − Transfers Out '
                '+ Adjustments & QC, and Closing Value = Opening Value + Value In − Value Out. '
                'Both are live formulas in the Excel export. Reversals are folded into the group '
                'they reverse — a cancelled receipt reduces Receipts rather than appearing as an '
                'issue — so no movement is counted twice. Quantities are in each item\'s base '
                'unit of measure, and closing quantities here should agree with the Stock on Hand '
                'report when the period runs to today.',
                header='How the reconciliation works',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        site = warehouse.name if warehouse else (project.project_name if project else None)
        if site:
            sub_title = f'{site} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
