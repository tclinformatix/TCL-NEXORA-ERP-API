"""
B6 — Stock Transfer Register.

Answers *"what moved between warehouses, and was it authorised?"*

Transfers into a project warehouse must be backed by an approved requisition —
that is the governance rule the transfer module enforces — so the register
reports requisition backing explicitly rather than leaving it implied.
"""

from django.db.models import Q

from inventory_management.stock_transfer.models import StockTransferLineItem, StockTransferStatus

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, BaseInventoryReport, ZERO,
    breakdown_section, card, cards_section, chart, column, countif,
    fmt_date, fmt_int, fmt_number, info_section, note_section, sumif,
    table_section, to_decimal,
)

STATUS_LABELS = dict(StockTransferStatus.choices)

DETAIL_COLUMNS = [
    column('transfer_no', 'Transfer No', width=1.3, excel_width=20),
    column('date', 'Date', 'date', width=0.9),
    column('source_warehouse', 'From Warehouse', width=1.6, excel_width=24),
    column('destination_warehouse', 'To Warehouse', width=1.6, excel_width=24),
    column('route', 'Route', width=2.0, excel_width=34),
    column('requisition_no', 'Requisition', width=1.2, excel_width=20),
    column('item_name', 'Item', width=1.8, excel_width=28),
    column('sku', 'SKU', width=1.0, excel_width=16),
    column('batch', 'Batch', width=0.9, excel_width=14),
    column('quantity', 'Quantity', FMT_NUMBER, width=1.0),
    column('unit_cost', 'Unit Cost', FMT_MONEY, width=1.0),
    column('total_cost', 'Value', FMT_MONEY, width=1.1, formula='={quantity}*{unit_cost}'),
    column('status', 'Status', width=1.0, align='center', excel_width=14),
]


class TransferRegisterReport(BaseInventoryReport):

    REPORT_NAME = 'Stock Transfer Register'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Transfer Register'

    def _queryset(self, params, company, date_from, date_to):
        queryset = (StockTransferLineItem.objects
                    .filter(stock_transfer__company=company,
                            stock_transfer__is_reversed=False,
                            stock_transfer__transfer_date__gte=date_from,
                            stock_transfer__transfer_date__lte=date_to)
                    .select_related('stock_transfer', 'stock_transfer__source_warehouse',
                                    'stock_transfer__destination_warehouse',
                                    'stock_transfer__requisition', 'item', 'batch'))

        warehouse = self.ctx.resolve_warehouse(params, company)
        if warehouse:
            # A warehouse filter means "everything that touched this warehouse",
            # in either direction — not just outbound.
            queryset = queryset.filter(
                Q(stock_transfer__source_warehouse=warehouse)
                | Q(stock_transfer__destination_warehouse=warehouse))
        category = self.ctx.resolve_category(params, company)
        if category:
            queryset = queryset.filter(item__sub_category__category=category)
        status = params.get('transfer_status')
        if status:
            queryset = queryset.filter(stock_transfer__status=status)
        search = (params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(item__name__icontains=search) | Q(item__sku__icontains=search)
                | Q(stock_transfer__transfer_no__icontains=search))
        return (queryset.order_by('-stock_transfer__transfer_date',
                                  'stock_transfer__transfer_no', 'line_no'),
                warehouse, category, status)

    @staticmethod
    def _rows(queryset):
        rows = []
        for line in queryset:
            transfer = line.stock_transfer
            source = transfer.source_warehouse.name
            destination = transfer.destination_warehouse.name
            requisition_no = getattr(transfer.requisition, 'requisition_no', '') or '—'
            rows.append({
                'transfer_no': transfer.transfer_no,
                'date': transfer.transfer_date,
                'source_warehouse': source,
                'destination_warehouse': destination,
                'route': f'{source} → {destination}',
                'requisition_no': requisition_no,
                'backed': 'Requisition-backed' if transfer.requisition_id else 'Not requisition-backed',
                'item_name': line.item.name,
                'sku': line.item.sku,
                'batch': getattr(line.batch, 'batch_number', '') or '—',
                'quantity': line.quantity or ZERO,
                'unit_cost': line.unit_cost or ZERO,
                'total_cost': line.total_cost or ZERO,
                'status': STATUS_LABELS.get(transfer.status, transfer.status),
            })
        return rows

    @staticmethod
    def _roll_up(rows, key):
        buckets = {}
        for row in rows:
            entry = buckets.setdefault(row[key], {
                key: row[key], 'lines': 0, 'quantity': ZERO, 'value': ZERO})
            entry['lines'] += 1
            entry['quantity'] += to_decimal(row['quantity'])
            entry['value'] += to_decimal(row['total_cost'])
        return sorted(buckets.values(), key=lambda entry: entry['value'], reverse=True)

    def _breakdown(self, rows, header, key, label, chart_kind):
        return breakdown_section(
            header=header,
            rows=self._roll_up(rows, key),
            columns=[
                column(key, label, width=2.0, excel_width=34),
                column('lines', 'Lines', FMT_INT, width=0.7, excel_agg=countif(key, key)),
                column('quantity', 'Quantity', FMT_NUMBER, width=1.1,
                       excel_agg=sumif(key, key, 'quantity')),
                column('value', 'Value', FMT_MONEY, width=1.2,
                       excel_agg=sumif(key, key, 'total_cost')),
            ],
            chart=chart(chart_kind, key, 'value', title=header),
            share_column='value',
            totals={'quantity': 'sum', 'value': 'sum'},
        )

    def build(self, params):
        company = self.ctx.resolve_company(params)
        date_from, date_to = self.ctx.date_range(params, default_days=30)
        queryset, warehouse, category, status = self._queryset(params, company, date_from, date_to)
        rows = self._rows(queryset)

        total_value = sum((to_decimal(row['total_cost']) for row in rows), ZERO)
        total_quantity = sum((to_decimal(row['quantity']) for row in rows), ZERO)
        transfer_count = queryset.values('stock_transfer_id').distinct().count()
        backed_lines = sum(1 for row in rows if row['requisition_no'] != '—')
        backed_pct = (backed_lines / len(rows) * 100) if rows else 0.0

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'warehouse': f'{warehouse.name} (in or out)' if warehouse else 'All Warehouses',
            'item_category': category.name if category else 'All Categories',
            'transfer_status': STATUS_LABELS.get(status, 'All Statuses'),
            'transfers': fmt_int(transfer_count),
            'transfer_lines': fmt_int(len(rows)),
            'requisition_backed_lines': f'{backed_lines} of {len(rows)} ({backed_pct:,.1f}%)',
        }

        sections = [
            cards_section([
                card('Transfers', fmt_int(transfer_count), color='primary', fmt=FMT_INT),
                card('Quantity Moved', fmt_number(total_quantity),
                     color='info', excel_sum='quantity'),
                card('Value Moved', fmt_number(total_value),
                     color='success', excel_sum='total_cost'),
                card('Requisition-backed Lines', f'{backed_pct:,.1f}%', color='warning'),
            ]),
            info_section(info),
            self._breakdown(rows, 'Transfers by Route', 'route', 'From → To', 'bar'),
            self._breakdown(rows, 'Transfers Out by Source Warehouse',
                            'source_warehouse', 'Source Warehouse', 'bar'),
            self._breakdown(rows, 'Transfers In by Destination Warehouse',
                            'destination_warehouse', 'Destination Warehouse', 'bar'),
            self._breakdown(rows, 'Authorisation', 'backed', 'Requisition Backing', 'donut'),
            table_section(
                header='Stock Transfer Register — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'quantity': 'sum', 'total_cost': 'sum'},
                empty_text='No stock transfers in the selected period.',
            ),
            note_section(
                'A transfer into a project warehouse must be backed by an approved requisition — '
                'the Requisition column shows which document authorised the movement, and the '
                'Authorisation breakdown shows how much of the period\'s movement was governed '
                'that way. A transfer is stock changing location, not consumption: it does not '
                'reduce company-wide stock, which is why the source and destination breakdowns '
                'both sum to the same value. Reversed transfers are excluded.',
                header='Transfers and authorisation',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        if warehouse:
            sub_title = f'{warehouse.name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
