"""
C5 — Batch Expiry & Traceability.

Answers *"what expires when, and how much value goes with it?"*

The report is built from stock balances rather than from the batch register, so
it shows batches that still hold quantity — a batch that has been fully issued
has nothing left to expire and would only pad the list. Every quality bucket is
included, not just Available, because quarantined stock expires on exactly the
same date and is easy to forget while it sits waiting for inspection.

Batches with no expiry date are reported in their own band rather than dropped:
an unset expiry on a batch-tracked item is a data gap worth seeing, not an
absence of risk.
"""

from django.db.models import Q

from inventory_management.stock_management.models import StockStatus, WarehouseStockBalance

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, BaseInventoryReport, ZERO,
    breakdown_section, card, cards_section, chart, column, countif,
    fmt_date, fmt_int, fmt_number, info_section, note_section, sumif,
    table_section, to_decimal,
)

STATUS_LABELS = dict(StockStatus.choices)

EXPIRED = 'Expired'
NO_EXPIRY = 'No expiry date recorded'

# (label, inclusive upper bound in days to expiry). Ordered soonest-first so the
# bands read as an urgency ladder.
BANDS = [
    (EXPIRED, -1),
    ('Expiring within 30 days', 30),
    ('Expiring in 31 – 60 days', 60),
    ('Expiring in 61 – 90 days', 90),
    ('Expiring beyond 90 days', None),
]

DETAIL_COLUMNS = [
    column('batch_no', 'Batch / Lot', width=1.4, excel_width=22),
    column('item_name', 'Item', width=2.0, excel_width=30),
    column('sku', 'SKU', width=1.0, excel_width=16),
    column('warehouse', 'Warehouse', width=1.4, excel_width=22),
    column('bin', 'Bin', width=1.0, excel_width=16),
    column('stock_status', 'Quality Status', width=1.1, align='center', excel_width=16),
    column('uom', 'UoM', width=0.5, align='center', excel_width=8),
    column('quantity', 'Quantity', FMT_NUMBER, width=1.0),
    column('value', 'Value at Risk', FMT_MONEY, width=1.2),
    column('manufacture_date', 'Manufactured', 'date', width=1.0),
    column('expiry_date', 'Expires', 'date', width=1.0),
    column('days_to_expiry', 'Days to Expiry', FMT_INT, width=1.0),
    column('band', 'Expiry Band', width=1.8, align='center', excel_width=28),
]


def classify(days_to_expiry):
    if days_to_expiry is None:
        return NO_EXPIRY
    for label, upper in BANDS:
        if upper is None:
            return label
        if days_to_expiry <= upper:
            return label
    return BANDS[-1][0]


class BatchExpiryReport(BaseInventoryReport):

    REPORT_NAME = 'Batch Expiry and Traceability'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Batch Expiry'

    def _queryset(self, params, company):
        # Batch-tracked stock only: a NULL batch is the non-batch default bucket
        # and has no expiry to report on.
        queryset = (WarehouseStockBalance.objects
                    .filter(company=company, batch__isnull=False, quantity__gt=0)
                    .select_related('item', 'item__base_uom', 'item__sub_category__category',
                                    'warehouse', 'bin', 'batch'))

        warehouse = self.ctx.resolve_warehouse(params, company)
        if warehouse:
            queryset = queryset.filter(warehouse=warehouse)
        category = self.ctx.resolve_category(params, company)
        if category:
            queryset = queryset.filter(item__sub_category__category=category)
        status = params.get('stock_status')
        if status:
            queryset = queryset.filter(stock_status=status)
        search = (params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(item__name__icontains=search) | Q(item__sku__icontains=search)
                | Q(batch__batch_number__icontains=search))
        return queryset.order_by('batch__expiry_date', 'item__name'), warehouse, category, status

    @staticmethod
    def _rows(queryset, today):
        rows = []
        for balance in queryset:
            batch = balance.batch
            expiry = batch.expiry_date
            days = (expiry - today).days if expiry else None
            rows.append({
                'batch_no': batch.batch_number,
                'item_name': balance.item.name,
                'sku': balance.item.sku,
                'category': getattr(getattr(balance.item.sub_category, 'category', None),
                                    'name', '') or '—',
                'warehouse': balance.warehouse.name,
                'bin': getattr(balance.bin, 'name', '') or '— (warehouse default)',
                'stock_status': STATUS_LABELS.get(balance.stock_status, balance.stock_status),
                'uom': getattr(balance.item.base_uom, 'symbol', '') or '',
                'quantity': balance.quantity or ZERO,
                'value': balance.total_value or ZERO,
                'manufacture_date': batch.manufacture_date,
                'expiry_date': expiry,
                'days_to_expiry': days,
                'band': classify(days),
            })
        # Soonest to expire first; undated batches sit at the end.
        rows.sort(key=lambda row: (row['days_to_expiry'] is None,
                                   row['days_to_expiry'] if row['days_to_expiry'] is not None else 0))
        return rows

    @staticmethod
    def _roll_up(rows, key, order=None):
        buckets = {}
        for row in rows:
            entry = buckets.setdefault(row[key], {
                key: row[key], 'lines': 0, 'quantity': ZERO, 'value': ZERO})
            entry['lines'] += 1
            entry['quantity'] += to_decimal(row['quantity'])
            entry['value'] += to_decimal(row['value'])
        if order:
            return [buckets[label] for label in order if label in buckets]
        return sorted(buckets.values(), key=lambda entry: entry['value'], reverse=True)

    def _breakdown(self, rows, header, key, label, chart_kind, order=None):
        return breakdown_section(
            header=header,
            rows=self._roll_up(rows, key, order),
            columns=[
                column(key, label, width=2.0, excel_width=32),
                column('lines', 'Stock Lines', FMT_INT, width=0.8, excel_agg=countif(key, key)),
                column('quantity', 'Quantity', FMT_NUMBER, width=1.1,
                       excel_agg=sumif(key, key, 'quantity')),
                column('value', 'Value', FMT_MONEY, width=1.2,
                       excel_agg=sumif(key, key, 'value')),
            ],
            chart=chart(chart_kind, key, 'value', title=header),
            share_column='value',
            totals={'quantity': 'sum', 'value': 'sum'},
        )

    def build(self, params):
        company = self.ctx.resolve_company(params)
        today = self.ctx.as_of(params)
        queryset, warehouse, category, status = self._queryset(params, company)
        rows = self._rows(queryset, today)

        by_band = {entry['band']: entry for entry in self._roll_up(rows, 'band')}

        def band_value(label):
            return to_decimal(by_band.get(label, {}).get('value', ZERO))

        expired_value = band_value(EXPIRED)
        near_value = band_value(BANDS[1][0]) + band_value(BANDS[2][0])
        total_value = sum((to_decimal(row['value']) for row in rows), ZERO)
        undated = sum(1 for row in rows if row['days_to_expiry'] is None)
        at_risk_pct = float((expired_value + near_value) / total_value * 100) if total_value else 0.0

        info = {
            'company': company.company_name,
            'assessed_as_at': fmt_date(today),
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'item_category': category.name if category else 'All Categories',
            'quality_status': STATUS_LABELS.get(status, 'All Statuses'),
            'batch_stock_lines': fmt_int(len(rows)),
            'lines_without_expiry_date': fmt_int(undated),
            'value_expired_or_due_within_60_days': (
                f'{fmt_number(expired_value + near_value)} ({at_risk_pct:,.1f}%)'),
        }

        sections = [
            cards_section([
                card('Already Expired', fmt_number(expired_value), color='danger'),
                card('Expiring within 30 Days', fmt_number(band_value(BANDS[1][0])),
                     color='warning'),
                card('Expiring in 31 – 60 Days', fmt_number(band_value(BANDS[2][0])),
                     color='info'),
                card('Total Batch Stock Value', fmt_number(total_value),
                     color='primary', excel_sum='value'),
            ], header='Value by Expiry Horizon'),
            info_section(info),
            self._breakdown(rows, 'Stock by Expiry Band', 'band', 'Expiry Band', 'donut',
                            order=[label for label, _ in BANDS] + [NO_EXPIRY]),
            self._breakdown(rows, 'Expiring Value by Item', 'item_name', 'Item', 'bar'),
            self._breakdown(rows, 'Expiring Value by Warehouse', 'warehouse', 'Warehouse', 'bar'),
            self._breakdown(rows, 'Expiring Value by Quality Status', 'stock_status',
                            'Quality Status', 'donut'),
            table_section(
                header='Batch Stock — Detail (soonest to expire first)',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'quantity': 'sum', 'value': 'sum'},
                empty_text='No batch-tracked stock is currently held.',
            ),
            note_section(
                'Only batches still holding quantity appear here — a fully issued batch has nothing '
                'left to expire. Every quality status is included, not just Available: stock sitting '
                'in Quarantine awaiting inspection expires on exactly the same date, and is the '
                'easiest to overlook. Days to Expiry is counted from the assessment date, so a '
                'negative figure means the batch is already past its expiry and the value shown is a '
                'loss waiting to be written off rather than stock available to use. Batches with no '
                'expiry date recorded are listed in their own band because an unset date on a '
                'batch-tracked item is a data gap, not an assurance that the stock will not perish.',
                header='What is included and how the bands are read',
            ),
        ]

        sub_title = f'As at {fmt_date(today)}'
        if warehouse:
            sub_title = f'{warehouse.name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
