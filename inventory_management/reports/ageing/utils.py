"""
A3 — Stock Ageing.

Answers *"how old is my stock, and how much value is at risk?"*

Age is measured from the earliest non-reversal inbound ledger date for the
(item, warehouse) pair — the point stock of that line first entered that
location. Under weighted average there are no cost layers to age individually,
so this is a location-level approximation and the report says so; FIFO layers are
aged by their own receipt date where they exist.
"""

from datetime import date

from django.db.models import Min, Q

from inventory_management.stock_management.models import (
    InventoryStockLedger, StockStatus, WarehouseStockBalance,
)

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, BaseInventoryReport, ZERO,
    breakdown_section, card, cards_section, chart, column, countif,
    fmt_date, fmt_int, fmt_number, info_section, note_section, sumif,
    table_section, to_decimal,
)

# (bucket key, label, inclusive upper bound in days — None for the open bucket)
BUCKETS = [
    ('b_0_30', '0 – 30 days', 30),
    ('b_31_60', '31 – 60 days', 60),
    ('b_61_90', '61 – 90 days', 90),
    ('b_90_plus', 'Over 90 days', None),
]
BUCKET_LABELS = {key: label for key, label, _ in BUCKETS}

STATUS_LABELS = dict(StockStatus.choices)


def bucket_for(age_days):
    for key, label, upper in BUCKETS:
        if upper is None or age_days <= upper:
            return key, label
    return BUCKETS[-1][0], BUCKETS[-1][1]


DETAIL_COLUMNS = [
    column('item_name', 'Item', width=2.0, excel_width=30),
    column('sku', 'SKU', width=1.0, excel_width=16),
    column('warehouse', 'Warehouse', width=1.3, excel_width=22),
    column('batch', 'Batch', width=0.9, excel_width=14),
    column('status', 'Status', width=1.0, align='center', excel_width=14),
    column('first_received', 'First Received', 'date', width=1.0),
    column('age_days', 'Age (days)', FMT_INT, width=0.9),
    column('bucket', 'Ageing Bucket', width=1.2, align='center', excel_width=16),
    column('quantity', 'Quantity', FMT_NUMBER, width=1.0),
    column('value', 'Value', FMT_MONEY, width=1.2),
] + [column(key, label, FMT_MONEY, width=1.0) for key, label, _ in BUCKETS]


class StockAgeingReport(BaseInventoryReport):

    REPORT_NAME = 'Stock Ageing'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Stock Ageing'

    def _queryset(self, params, company):
        queryset = (WarehouseStockBalance.objects
                    .filter(company=company, quantity__gt=0)
                    .select_related('item', 'warehouse', 'batch'))

        warehouse = self.ctx.resolve_warehouse(params, company)
        if warehouse:
            queryset = queryset.filter(warehouse=warehouse)
        category = self.ctx.resolve_category(params, company)
        if category:
            queryset = queryset.filter(item__sub_category__category=category)

        # Ageing is about usable stock unless a status is explicitly asked for.
        stock_status = params.get('stock_status')
        queryset = queryset.filter(stock_status=stock_status or StockStatus.AVAILABLE)

        search = (params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(item__name__icontains=search) | Q(item__sku__icontains=search))
        return queryset.order_by('item__name'), warehouse, category, stock_status

    @staticmethod
    def _first_inbound_dates(company, pairs):
        """
        One query for the earliest inbound date of every (item, warehouse) on the
        report — the per-row lookup this replaces was an N+1 over the ledger.
        """
        if not pairs:
            return {}
        item_ids = {item_id for item_id, _ in pairs}
        warehouse_ids = {warehouse_id for _, warehouse_id in pairs}
        rows = (InventoryStockLedger.objects
                .filter(company=company, quantity_in__gt=0, is_reversal=False,
                        item_id__in=item_ids, warehouse_id__in=warehouse_ids)
                .values('item_id', 'warehouse_id')
                .annotate(first_date=Min('date')))
        return {(row['item_id'], row['warehouse_id']): row['first_date'] for row in rows}

    def _rows(self, queryset, company, today):
        balances = list(queryset)
        first_dates = self._first_inbound_dates(
            company, [(balance.item_id, balance.warehouse_id) for balance in balances])

        rows = []
        for balance in balances:
            first = first_dates.get((balance.item_id, balance.warehouse_id))
            age_days = (today - first).days if first else 0
            key, label = bucket_for(age_days)
            value = balance.total_value or ZERO
            row = {
                'item_name': balance.item.name,
                'sku': balance.item.sku,
                'warehouse': balance.warehouse.name,
                'batch': getattr(balance.batch, 'batch_number', '') or '—',
                'status': STATUS_LABELS.get(balance.stock_status, balance.stock_status),
                'first_received': first,
                'age_days': age_days,
                'bucket': label,
                'quantity': balance.quantity or ZERO,
                'value': value,
            }
            # One value column per bucket so the stacked chart, the bucket totals
            # and the Excel SUMIFs all read off the same rows.
            for bucket_key, _, _ in BUCKETS:
                row[bucket_key] = value if bucket_key == key else ZERO
            rows.append(row)

        rows.sort(key=lambda entry: entry['age_days'], reverse=True)
        return rows

    @staticmethod
    def _bucket_rows(rows):
        summary = []
        for key, label, _ in BUCKETS:
            matching = [row for row in rows if row['bucket'] == label]
            summary.append({
                'bucket': label,
                'lines': len(matching),
                'quantity': sum((to_decimal(row['quantity']) for row in matching), ZERO),
                'value': sum((to_decimal(row['value']) for row in matching), ZERO),
            })
        return summary

    @staticmethod
    def _warehouse_rows(rows):
        buckets = {}
        for row in rows:
            entry = buckets.setdefault(row['warehouse'], {
                'warehouse': row['warehouse'], 'value': ZERO,
                **{key: ZERO for key, _, _ in BUCKETS}})
            entry['value'] += to_decimal(row['value'])
            for key, _, _ in BUCKETS:
                entry[key] += to_decimal(row[key])
        return sorted(buckets.values(), key=lambda entry: entry['value'], reverse=True)

    def build(self, params):
        company = self.ctx.resolve_company(params)
        queryset, warehouse, category, stock_status = self._queryset(params, company)
        today = date.today()
        rows = self._rows(queryset, company, today)

        bucket_rows = self._bucket_rows(rows)
        total_value = sum((to_decimal(row['value']) for row in rows), ZERO)
        total_quantity = sum((to_decimal(row['quantity']) for row in rows), ZERO)
        by_bucket = {row['bucket']: row for row in bucket_rows}

        info = {
            'company': company.company_name,
            'aged_as_at': fmt_date(today),
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'item_category': category.name if category else 'All Categories',
            'stock_status': STATUS_LABELS.get(stock_status or StockStatus.AVAILABLE),
            'item_search': (params.get('search') or '').strip() or '—',
            'stock_lines': fmt_int(len(rows)),
            'total_value': fmt_number(total_value),
        }

        sections = [
            cards_section([
                card(BUCKET_LABELS['b_0_30'], fmt_number(by_bucket.get('0 – 30 days', {}).get('value', ZERO)),
                     color='success', excel_sum='b_0_30'),
                card(BUCKET_LABELS['b_31_60'], fmt_number(by_bucket.get('31 – 60 days', {}).get('value', ZERO)),
                     color='info', excel_sum='b_31_60'),
                card(BUCKET_LABELS['b_61_90'], fmt_number(by_bucket.get('61 – 90 days', {}).get('value', ZERO)),
                     color='warning', excel_sum='b_61_90'),
                card(BUCKET_LABELS['b_90_plus'], fmt_number(by_bucket.get('Over 90 days', {}).get('value', ZERO)),
                     color='danger', excel_sum='b_90_plus'),
            ], header='Value at Risk by Age'),
            info_section(info),
            breakdown_section(
                header='Ageing Buckets',
                rows=bucket_rows,
                columns=[
                    column('bucket', 'Ageing Bucket', width=1.5, excel_width=20),
                    column('lines', 'Lines', FMT_INT, width=0.7,
                           excel_agg=countif('bucket', 'bucket')),
                    column('quantity', 'Quantity', FMT_NUMBER, width=1.1,
                           excel_agg=sumif('bucket', 'bucket', 'quantity')),
                    column('value', 'Value', FMT_MONEY, width=1.2,
                           excel_agg=sumif('bucket', 'bucket', 'value')),
                ],
                chart=chart('donut', 'bucket', 'value', title='Value by Age Bucket'),
                share_column='value',
                totals={'quantity': 'sum', 'value': 'sum'},
            ),
            breakdown_section(
                header='Ageing Profile by Warehouse',
                rows=self._warehouse_rows(rows),
                columns=[column('warehouse', 'Warehouse', width=1.6, excel_width=26)]
                + [column(key, label, FMT_MONEY, width=1.0,
                          excel_agg=sumif('warehouse', 'warehouse', key))
                   for key, label, _ in BUCKETS],
                chart=chart('stacked_bar', 'warehouse', None,
                            title='Age Profile by Warehouse',
                            series=[(key, label) for key, label, _ in BUCKETS]),
                totals={key: 'sum' for key, _, _ in BUCKETS},
            ),
            table_section(
                header='Stock Ageing — Detail (oldest first)',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'quantity': 'sum', 'value': 'sum',
                        **{key: 'sum' for key, _, _ in BUCKETS}},
                empty_text='No stock matches the selected filters.',
            ),
            note_section(
                'Age is counted from the earliest non-reversal receipt of that item into that '
                'warehouse, so it measures how long stock has been held at the location rather '
                'than the age of any individual unit. Weighted-average items carry no per-unit '
                'cost layers, so this is deliberately an approximation — treat the buckets as a '
                'risk signal for slow-moving capital, and read them together with the '
                'Slow-moving & Dead Stock report before writing anything down.',
                header='How age is measured',
            ),
        ]

        sub_title = f'Aged as at {fmt_date(today)}'
        if warehouse:
            sub_title = f'{warehouse.name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
