"""
C2 — Slow-moving, Non-moving & Dead Stock.

Answers *"what is my working capital stuck in?"*

Classification is by days since the last *outbound* movement, because an item
that keeps being received but never issued is precisely the problem this report
exists to surface. Value-only write-downs are ignored — a revaluation is not
evidence that stock moved.
"""

from datetime import date

from django.db.models import Max, Min, Q

from inventory_management.stock_management.models import (
    InventoryStockLedger, StockMovementType, StockStatus, WarehouseStockBalance,
)

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, BaseInventoryReport, ZERO,
    breakdown_section, card, cards_section, chart, column, countif,
    fmt_date, fmt_int, fmt_number, info_section, note_section, sumif,
    table_section, to_decimal,
)

# Outbound movement that proves the stock is being used. VALUE_ADJUSTMENT_OUT is
# excluded on purpose: it carries value but no quantity, so it is a write-down,
# not consumption.
CONSUMING_TYPES = [
    StockMovementType.MATERIAL_ISSUE_OUT,
    StockMovementType.SALES_ISSUE,
    StockMovementType.PRODUCTION_ISSUE,
    StockMovementType.INTERNAL_TRANSFER_OUT,
    StockMovementType.ADJUSTMENT_OUT,
    StockMovementType.QC_SCRAP_OUT,
]

# (label, inclusive upper bound in days since last issue — None for the open band)
BANDS = [
    ('Fast moving (issued < 30 days)', 30),
    ('Slow moving (30 – 90 days)', 90),
    ('Non-moving (90 – 180 days)', 180),
    ('Dead stock (over 180 days / never issued)', None),
]

DETAIL_COLUMNS = [
    column('item_name', 'Item', width=2.1, excel_width=32),
    column('sku', 'SKU', width=1.0, excel_width=16),
    column('category', 'Category', width=1.4, excel_width=22),
    column('warehouse', 'Warehouse', width=1.4, excel_width=22),
    column('uom', 'UoM', width=0.5, align='center', excel_width=8),
    column('quantity', 'Quantity', FMT_NUMBER, width=1.0),
    column('value', 'Value at Risk', FMT_MONEY, width=1.2),
    column('last_issue', 'Last Issued', 'date', width=1.0),
    column('days_idle', 'Days Idle', FMT_INT, width=0.9),
    column('classification', 'Classification', width=2.0, align='center', excel_width=32),
]


def classify(days_idle):
    for label, upper in BANDS:
        if upper is None or days_idle <= upper:
            return label
    return BANDS[-1][0]


class DeadStockReport(BaseInventoryReport):

    REPORT_NAME = 'Slow-moving and Dead Stock'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Dead Stock'

    @staticmethod
    def _last_issue_dates(company, pairs):
        """Latest consuming movement per (item, warehouse), in one query."""
        if not pairs:
            return {}
        rows = (InventoryStockLedger.objects
                .filter(company=company, is_reversal=False,
                        movement_type__in=CONSUMING_TYPES,
                        item_id__in={item for item, _ in pairs},
                        warehouse_id__in={warehouse for _, warehouse in pairs})
                .values('item_id', 'warehouse_id')
                .annotate(last_date=Max('date')))
        return {(row['item_id'], row['warehouse_id']): row['last_date'] for row in rows}

    def build(self, params):
        company = self.ctx.resolve_company(params)
        warehouse = self.ctx.resolve_warehouse(params, company)
        category = self.ctx.resolve_category(params, company)
        today = date.today()

        balances = (WarehouseStockBalance.objects
                    .filter(company=company, quantity__gt=0,
                            stock_status=StockStatus.AVAILABLE)
                    .select_related('item', 'item__base_uom',
                                    'item__sub_category__category', 'warehouse'))
        if warehouse:
            balances = balances.filter(warehouse=warehouse)
        if category:
            balances = balances.filter(item__sub_category__category=category)
        search = (params.get('search') or '').strip()
        if search:
            balances = balances.filter(
                Q(item__name__icontains=search) | Q(item__sku__icontains=search))

        balance_list = list(balances)
        last_issues = self._last_issue_dates(
            company, [(balance.item_id, balance.warehouse_id) for balance in balance_list])

        # An item never issued is aged from its first receipt, so a brand-new
        # receipt is not immediately branded dead stock.
        first_receipts = {}
        if balance_list:
            for row in (InventoryStockLedger.objects
                        .filter(company=company, quantity_in__gt=0, is_reversal=False,
                                item_id__in={b.item_id for b in balance_list},
                                warehouse_id__in={b.warehouse_id for b in balance_list})
                        .values('item_id', 'warehouse_id')
                        .annotate(first_date=Min('date'))):
                first_receipts[(row['item_id'], row['warehouse_id'])] = row['first_date']

        rows = []
        for balance in balance_list:
            key = (balance.item_id, balance.warehouse_id)
            last_issue = last_issues.get(key)
            anchor = last_issue or first_receipts.get(key)
            days_idle = (today - anchor).days if anchor else 0
            rows.append({
                'item_name': balance.item.name,
                'sku': balance.item.sku,
                'category': getattr(getattr(balance.item.sub_category, 'category', None),
                                    'name', '') or '—',
                'warehouse': balance.warehouse.name,
                'uom': getattr(balance.item.base_uom, 'symbol', '') or '',
                'quantity': balance.quantity or ZERO,
                'value': balance.total_value or ZERO,
                'last_issue': last_issue,
                'days_idle': days_idle,
                'classification': classify(days_idle),
            })

        rows.sort(key=lambda row: (row['days_idle'], to_decimal(row['value'])), reverse=True)

        total_value = sum((to_decimal(row['value']) for row in rows), ZERO)
        by_band = {entry['classification']: entry
                   for entry in self._roll_up(rows, 'classification')}
        locked = sum((to_decimal(by_band.get(label, {}).get('value', ZERO))
                      for label, upper in BANDS if upper is None or upper > 90), ZERO)
        locked_pct = float(locked / total_value * 100) if total_value else 0.0

        info = {
            'company': company.company_name,
            'assessed_as_at': fmt_date(today),
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'item_category': category.name if category else 'All Categories',
            'item_search': search or '—',
            'stock_lines': fmt_int(len(rows)),
            'total_available_value': fmt_number(total_value),
            'capital_locked_over_90_days': f'{fmt_number(locked)} ({locked_pct:,.1f}%)',
        }

        sections = [
            cards_section([
                card(BANDS[0][0], fmt_number(by_band.get(BANDS[0][0], {}).get('value', ZERO)),
                     color='success'),
                card(BANDS[1][0], fmt_number(by_band.get(BANDS[1][0], {}).get('value', ZERO)),
                     color='info'),
                card(BANDS[2][0], fmt_number(by_band.get(BANDS[2][0], {}).get('value', ZERO)),
                     color='warning'),
                card(BANDS[3][0], fmt_number(by_band.get(BANDS[3][0], {}).get('value', ZERO)),
                     color='danger'),
            ], header='Value at Risk by Movement Band'),
            info_section(info),
            breakdown_section(
                header='Stock by Movement Band',
                rows=[entry for entry in
                      (by_band.get(label) for label, _ in BANDS) if entry],
                columns=[
                    column('classification', 'Classification', width=2.2, excel_width=34),
                    column('lines', 'Lines', FMT_INT, width=0.8,
                           excel_agg=countif('classification', 'classification')),
                    column('quantity', 'Quantity', FMT_NUMBER, width=1.1,
                           excel_agg=sumif('classification', 'classification', 'quantity')),
                    column('value', 'Value', FMT_MONEY, width=1.2,
                           excel_agg=sumif('classification', 'classification', 'value')),
                ],
                chart=chart('donut', 'classification', 'value', title='Value by Movement Band'),
                share_column='value',
                totals={'quantity': 'sum', 'value': 'sum'},
            ),
            breakdown_section(
                header='Idle Value by Warehouse',
                rows=self._roll_up(rows, 'warehouse'),
                columns=[
                    column('warehouse', 'Warehouse', width=1.8, excel_width=26),
                    column('lines', 'Lines', FMT_INT, width=0.8,
                           excel_agg=countif('warehouse', 'warehouse')),
                    column('quantity', 'Quantity', FMT_NUMBER, width=1.1,
                           excel_agg=sumif('warehouse', 'warehouse', 'quantity')),
                    column('value', 'Value', FMT_MONEY, width=1.2,
                           excel_agg=sumif('warehouse', 'warehouse', 'value')),
                ],
                chart=chart('bar', 'warehouse', 'value', title='Value by Warehouse'),
                share_column='value',
                totals={'quantity': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Idle Stock — Detail (longest idle first)',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'quantity': 'sum', 'value': 'sum'},
                empty_text='No available stock to assess.',
            ),
            note_section(
                'Days Idle counts from the last issue, transfer out, write-off or scrap of that '
                'item from that warehouse — the movements that prove stock is being used. An item '
                'that has never been issued is aged from its receipt instead, so newly received '
                'stock is not mislabelled as dead. Value-only write-downs are ignored, because a '
                'revaluation is not movement. Only Available stock is assessed: quarantined and '
                'rejected stock is a quality problem, not an idleness one.',
                header='What counts as movement',
            ),
        ]

        sub_title = f'Assessed as at {fmt_date(today)}'
        if warehouse:
            sub_title = f'{warehouse.name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}

    @staticmethod
    def _roll_up(rows, key):
        buckets = {}
        for row in rows:
            entry = buckets.setdefault(row[key], {
                key: row[key], 'lines': 0, 'quantity': ZERO, 'value': ZERO})
            entry['lines'] += 1
            entry['quantity'] += to_decimal(row['quantity'])
            entry['value'] += to_decimal(row['value'])
        return sorted(buckets.values(), key=lambda entry: entry['value'], reverse=True)
