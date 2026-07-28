"""
B7 — Stock Adjustment & Write-off.

Answers *"what was written on or off, why, and what did it hit in the GL?"*

Adjustments are the most audited movement in inventory because they change stock
without a trading document behind them. The register therefore leads with the
reason code and the GL account each reason routes to, and separates write-ons
from write-offs rather than netting them into one figure.
"""

from django.db.models import Q

from inventory_management.stock_adjustment.models import (
    AdjustmentDirection, StockAdjustmentLineItem, StockAdjustmentReason,
    StockAdjustmentReasonAccount, StockAdjustmentStatus,
)

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, BaseInventoryReport, ZERO,
    breakdown_section, card, cards_section, chart, column, countif,
    fmt_date, fmt_int, fmt_number, info_section, note_section, sumif,
    table_section, to_decimal,
)

STATUS_LABELS = dict(StockAdjustmentStatus.choices)
REASON_LABELS = dict(StockAdjustmentReason.choices)
DIRECTION_LABELS = dict(AdjustmentDirection.choices)

WRITE_ON = 'Write-on (stock increased)'
WRITE_OFF = 'Write-off (stock reduced)'

DETAIL_COLUMNS = [
    column('adjustment_no', 'Adjustment No', width=1.4, excel_width=20),
    column('date', 'Date', 'date', width=0.9),
    column('warehouse', 'Warehouse', width=1.4, excel_width=22),
    column('reason', 'Reason', width=1.7, excel_width=26),
    column('direction', 'Direction', width=1.5, align='center', excel_width=22),
    column('item_name', 'Item', width=1.8, excel_width=28),
    column('sku', 'SKU', width=1.0, excel_width=16),
    column('quantity', 'Quantity', FMT_NUMBER, width=1.0),
    column('unit_cost', 'Unit Cost', FMT_MONEY, width=1.0),
    column('total_cost', 'Value', FMT_MONEY, width=1.1, formula='={quantity}*{unit_cost}'),
    column('signed_value', 'Value Impact ±', FMT_MONEY, width=1.2),
    column('gl_account', 'GL Account', width=1.6, excel_width=26),
    column('physical_count_no', 'Count Ref', width=1.1, excel_width=18),
    column('status', 'Status', width=1.0, align='center', excel_width=14),
]


class AdjustmentRegisterReport(BaseInventoryReport):

    REPORT_NAME = 'Stock Adjustment and Write-off'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Adjustments'

    def _queryset(self, params, company, date_from, date_to):
        queryset = (StockAdjustmentLineItem.objects
                    .filter(stock_adjustment__company=company,
                            stock_adjustment__is_reversed=False,
                            stock_adjustment__adjustment_date__gte=date_from,
                            stock_adjustment__adjustment_date__lte=date_to)
                    .select_related('stock_adjustment', 'stock_adjustment__warehouse',
                                    'stock_adjustment__physical_count', 'item'))

        warehouse = self.ctx.resolve_warehouse(params, company)
        if warehouse:
            queryset = queryset.filter(stock_adjustment__warehouse=warehouse)
        category = self.ctx.resolve_category(params, company)
        if category:
            queryset = queryset.filter(item__sub_category__category=category)
        reason = params.get('reason_code')
        if reason:
            queryset = queryset.filter(stock_adjustment__reason_code=reason)
        status = params.get('adjustment_status')
        if status:
            queryset = queryset.filter(stock_adjustment__status=status)
        search = (params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(item__name__icontains=search) | Q(item__sku__icontains=search)
                | Q(stock_adjustment__adjustment_no__icontains=search))
        return (queryset.order_by('-stock_adjustment__adjustment_date',
                                  'stock_adjustment__adjustment_no', 'line_no'),
                warehouse, category, reason, status)

    @staticmethod
    def _reason_accounts(company):
        """Reason code → configured GL account, so the register shows where it posts."""
        mapping = {}
        for row in StockAdjustmentReasonAccount.objects.filter(
                company=company, is_active=True).select_related('gl_account'):
            account = row.gl_account
            label = getattr(account, 'name', None) or getattr(account, 'account_name', '')
            code = getattr(account, 'code', None) or getattr(account, 'account_code', '')
            mapping[row.reason_code] = f'{code} — {label}'.strip(' —') or '—'
        return mapping

    def _rows(self, queryset, reason_accounts):
        rows = []
        for line in queryset:
            adjustment = line.stock_adjustment
            value = line.total_cost or ZERO
            is_in = line.direction == AdjustmentDirection.IN
            rows.append({
                'adjustment_no': adjustment.adjustment_no,
                'date': adjustment.adjustment_date,
                'warehouse': adjustment.warehouse.name,
                'reason': REASON_LABELS.get(adjustment.reason_code, adjustment.reason_code or '—'),
                'direction': WRITE_ON if is_in else WRITE_OFF,
                'item_name': line.item.name,
                'sku': line.item.sku,
                'quantity': line.quantity or ZERO,
                'unit_cost': line.unit_cost or ZERO,
                'total_cost': value,
                'signed_value': value if is_in else -value,
                'gl_account': reason_accounts.get(adjustment.reason_code, '— (not configured)'),
                'physical_count_no': getattr(adjustment.physical_count, 'count_no', '') or '—',
                'status': STATUS_LABELS.get(adjustment.status, adjustment.status),
            })
        return rows

    @staticmethod
    def _roll_up(rows, key):
        buckets = {}
        for row in rows:
            entry = buckets.setdefault(row[key], {
                key: row[key], 'lines': 0, 'quantity': ZERO,
                'value': ZERO, 'net_value': ZERO})
            entry['lines'] += 1
            entry['quantity'] += to_decimal(row['quantity'])
            entry['value'] += to_decimal(row['total_cost'])
            entry['net_value'] += to_decimal(row['signed_value'])
        return sorted(buckets.values(), key=lambda entry: entry['value'], reverse=True)

    def _breakdown(self, rows, header, key, label, chart_kind):
        return breakdown_section(
            header=header,
            rows=self._roll_up(rows, key),
            columns=[
                column(key, label, width=1.9, excel_width=30),
                column('lines', 'Lines', FMT_INT, width=0.7, excel_agg=countif(key, key)),
                column('quantity', 'Quantity', FMT_NUMBER, width=1.1,
                       excel_agg=sumif(key, key, 'quantity')),
                column('value', 'Gross Value', FMT_MONEY, width=1.2,
                       excel_agg=sumif(key, key, 'total_cost')),
                column('net_value', 'Net Impact ±', FMT_MONEY, width=1.2,
                       excel_agg=sumif(key, key, 'signed_value')),
            ],
            chart=chart(chart_kind, key, 'value', title=header),
            share_column='value',
            totals={'quantity': 'sum', 'value': 'sum', 'net_value': 'sum'},
        )

    def build(self, params):
        company = self.ctx.resolve_company(params)
        date_from, date_to = self.ctx.date_range(params, default_days=30)
        queryset, warehouse, category, reason, status = self._queryset(
            params, company, date_from, date_to)
        rows = self._rows(queryset, self._reason_accounts(company))

        write_on = sum((to_decimal(row['total_cost']) for row in rows
                        if row['direction'] == WRITE_ON), ZERO)
        write_off = sum((to_decimal(row['total_cost']) for row in rows
                         if row['direction'] == WRITE_OFF), ZERO)
        adjustment_count = queryset.values('stock_adjustment_id').distinct().count()
        unmapped = sum(1 for row in rows if row['gl_account'].startswith('—'))

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'item_category': category.name if category else 'All Categories',
            'reason_code': REASON_LABELS.get(reason, 'All Reasons'),
            'adjustment_status': STATUS_LABELS.get(status, 'All Statuses'),
            'adjustments': fmt_int(adjustment_count),
            'lines_without_gl_mapping': fmt_int(unmapped),
        }

        sections = [
            cards_section([
                card('Adjustments', fmt_int(adjustment_count), color='primary', fmt=FMT_INT),
                card('Written On (+)', fmt_number(write_on), color='success'),
                card('Written Off (−)', fmt_number(write_off), color='danger'),
                card('Net Value Impact', fmt_number(write_on - write_off),
                     color='warning', excel_sum='signed_value'),
            ]),
            info_section(info),
            self._breakdown(rows, 'Adjustments by Reason', 'reason', 'Reason', 'donut'),
            self._breakdown(rows, 'Adjustments by Direction', 'direction', 'Direction', 'donut'),
            self._breakdown(rows, 'Adjustments by Warehouse', 'warehouse', 'Warehouse', 'bar'),
            self._breakdown(rows, 'Adjustments by GL Account', 'gl_account', 'GL Account', 'bar'),
            table_section(
                header='Stock Adjustments — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'quantity': 'sum', 'total_cost': 'sum', 'signed_value': 'sum'},
                empty_text='No stock adjustments in the selected period.',
            ),
            note_section(
                'Write-ons and write-offs are reported separately as well as netted, because a '
                'small net figure can hide large movement in both directions. Value Impact is '
                'signed: positive increases inventory, negative reduces it. The GL Account column '
                'is the account the reason code is configured to post to — lines showing '
                '"not configured" will have fallen back to the category default, so the reason '
                'mapping should be completed. Count Ref links an adjustment raised from a physical '
                'count back to that count, which is where variance should be investigated. '
                'Reversed adjustments are excluded.',
                header='Why write-ons and write-offs are shown separately',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        if warehouse:
            sub_title = f'{warehouse.name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
