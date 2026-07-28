"""
B5 — Goods Receipt Register (with Landed Cost).

Answers *"what came in, from whom, and at what landed cost?"*

Landed cost matters here: IAS 2 puts transport and handling into the cost of
inventory, so the register shows the base receipt value, the transport and
load/unload allocated to each line, and the resulting landed unit cost — and
states the uplift those add-ons represent over base cost.
"""

from django.db.models import Q

from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNoteLineItem, GoodsReceiptNoteSource, GoodsReceiptNoteStatus,
)

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, BaseInventoryReport, ZERO,
    GRN_LINE_SELECT_RELATED, breakdown_section, card, cards_section, chart,
    column, countif, fmt_date, fmt_int, fmt_number, grn_line_item,
    grn_line_item_q, info_section, note_section, scope_to_company, sumif,
    table_section, to_decimal, vendor_name,
)

STATUS_LABELS = dict(GoodsReceiptNoteStatus.choices)
SOURCE_LABELS = dict(GoodsReceiptNoteSource.choices)

DETAIL_COLUMNS = [
    column('grn_no', 'GRN No', width=1.2, excel_width=18),
    column('date', 'Date', 'date', width=0.9),
    column('source_type', 'Source', width=1.0, align='center', excel_width=16),
    column('vendor', 'Vendor', width=1.7, excel_width=26),
    column('po_no', 'PO No', width=1.1, excel_width=18),
    column('warehouse', 'Warehouse', width=1.2, excel_width=20),
    column('item_name', 'Item', width=1.8, excel_width=28),
    column('sku', 'SKU', width=1.0, excel_width=16),
    column('received_qty', 'Received', FMT_NUMBER, width=1.0),
    column('accepted_qty', 'Accepted', FMT_NUMBER, width=1.0),
    column('rejected_qty', 'Rejected', FMT_NUMBER, width=1.0),
    column('base_cost', 'Base Cost', FMT_MONEY, width=1.1,
           formula='={received_qty}*{unit_cost}'),
    column('unit_cost', 'Unit Cost', FMT_MONEY, width=1.0),
    column('transport_cost', 'Transport', FMT_MONEY, width=1.0),
    column('load_unload_cost', 'Load/Unload', FMT_MONEY, width=1.0),
    column('landed_value', 'Landed Value', FMT_MONEY, width=1.1,
           formula='={base_cost}+{transport_cost}+{load_unload_cost}'),
    column('landed_unit_cost', 'Landed Unit Cost', FMT_MONEY, width=1.1,
           formula='=IF({received_qty}=0,0,{landed_value}/{received_qty})'),
    column('status', 'Status', width=1.0, align='center', excel_width=14),
]


class GRNRegisterReport(BaseInventoryReport):

    REPORT_NAME = 'Goods Receipt Register'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Goods Receipt Register'

    def _queryset(self, params, company, date_from, date_to):
        # A GRN carries no company FK; ``scope_to_company`` owns the route (see
        # reports.base.domain — the obvious purchase_order route drops every
        # requisition-general receipt).
        queryset = (scope_to_company(GoodsReceiptNoteLineItem.objects.all(), company)
                    .filter(grn__is_reversed=False,
                            grn__receive_date__gte=date_from, grn__receive_date__lte=date_to)
                    .select_related('grn', 'grn__warehouse', 'grn__purchase_order',
                                    'grn__purchase_order__supplier',
                                    *GRN_LINE_SELECT_RELATED))

        warehouse = self.ctx.resolve_warehouse(params, company)
        if warehouse:
            queryset = queryset.filter(grn__warehouse=warehouse)
        category = self.ctx.resolve_category(params, company)
        if category:
            queryset = queryset.filter(
                grn_line_item_q('sub_category__category', category))
        status = params.get('grn_status')
        if status:
            queryset = queryset.filter(grn__status=status)
        search = (params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                grn_line_item_q('name', search, lookup='icontains')
                | grn_line_item_q('sku', search, lookup='icontains')
                | Q(grn__grn_no__icontains=search))
        return queryset.order_by('-grn__receive_date', 'grn__grn_no', 'line_no'), warehouse, category

    def _rows(self, queryset):
        rows = []
        for line in queryset:
            grn = line.grn
            item = grn_line_item(line)
            received = line.received_quantity or ZERO
            unit_cost = line.received_unit_cost or ZERO
            base_cost = received * unit_cost
            transport = line.transport_cost or ZERO
            load_unload = line.load_unload_cost or ZERO
            landed_value = base_cost + transport + load_unload
            rows.append({
                'grn_no': grn.grn_no,
                'date': grn.receive_date,
                'source_type': SOURCE_LABELS.get(grn.source_type, grn.source_type or '—'),
                'vendor': vendor_name(grn),
                'po_no': getattr(grn.purchase_order, 'po_no', '') or '—',
                'warehouse': grn.warehouse.name,
                'item_name': getattr(item, 'name', '') or '— (non-stock line)',
                'sku': getattr(item, 'sku', '') or '—',
                'received_qty': received,
                'accepted_qty': line.accepted_quantity or ZERO,
                'rejected_qty': line.rejected_quantity or ZERO,
                'unit_cost': unit_cost,
                'base_cost': base_cost,
                'transport_cost': transport,
                'load_unload_cost': load_unload,
                'landed_value': landed_value,
                'landed_unit_cost': (landed_value / received) if received else ZERO,
                'status': STATUS_LABELS.get(grn.status, grn.status),
            })
        return rows

    @staticmethod
    def _roll_up(rows, key):
        buckets = {}
        for row in rows:
            entry = buckets.setdefault(row[key], {
                key: row[key], 'lines': 0, 'received': ZERO, 'rejected': ZERO,
                'base_cost': ZERO, 'landed_value': ZERO})
            entry['lines'] += 1
            entry['received'] += to_decimal(row['received_qty'])
            entry['rejected'] += to_decimal(row['rejected_qty'])
            entry['base_cost'] += to_decimal(row['base_cost'])
            entry['landed_value'] += to_decimal(row['landed_value'])
        return sorted(buckets.values(), key=lambda entry: entry['landed_value'], reverse=True)

    def _breakdown(self, rows, header, key, label, chart_kind):
        return breakdown_section(
            header=header,
            rows=self._roll_up(rows, key),
            columns=[
                column(key, label, width=1.9, excel_width=30),
                column('lines', 'Lines', FMT_INT, width=0.7, excel_agg=countif(key, key)),
                column('received', 'Received Qty', FMT_NUMBER, width=1.1,
                       excel_agg=sumif(key, key, 'received_qty')),
                column('base_cost', 'Base Cost', FMT_MONEY, width=1.1,
                       excel_agg=sumif(key, key, 'base_cost')),
                column('landed_value', 'Landed Value', FMT_MONEY, width=1.2,
                       excel_agg=sumif(key, key, 'landed_value')),
            ],
            chart=chart(chart_kind, key, 'landed_value', title=header),
            share_column='landed_value',
            totals={'received': 'sum', 'base_cost': 'sum', 'landed_value': 'sum'},
        )

    def build(self, params):
        company = self.ctx.resolve_company(params)
        date_from, date_to = self.ctx.date_range(params, default_days=30)
        queryset, warehouse, category = self._queryset(params, company, date_from, date_to)
        rows = self._rows(queryset)

        base_cost = sum((to_decimal(row['base_cost']) for row in rows), ZERO)
        landed_value = sum((to_decimal(row['landed_value']) for row in rows), ZERO)
        received = sum((to_decimal(row['received_qty']) for row in rows), ZERO)
        rejected = sum((to_decimal(row['rejected_qty']) for row in rows), ZERO)
        add_on = landed_value - base_cost
        uplift = float(add_on / base_cost * 100) if base_cost else 0.0
        grn_count = queryset.values('grn_id').distinct().count()

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'item_category': category.name if category else 'All Categories',
            'grn_status': STATUS_LABELS.get(params.get('grn_status'), 'All Statuses'),
            'receipts': fmt_int(grn_count),
            'receipt_lines': fmt_int(len(rows)),
            'landed_cost_uplift': f'{uplift:,.2f}%',
        }

        sections = [
            cards_section([
                card('Goods Receipts', fmt_int(grn_count), color='primary', fmt=FMT_INT),
                card('Quantity Received', fmt_number(received),
                     color='info', excel_sum='received_qty'),
                card('Base Receipt Value', fmt_number(base_cost),
                     color='muted', excel_sum='base_cost'),
                card('Landed Value', fmt_number(landed_value),
                     color='success', excel_sum='landed_value'),
            ]),
            info_section(info),
            self._breakdown(rows, 'Receipts by Vendor', 'vendor', 'Vendor', 'bar'),
            self._breakdown(rows, 'Receipts by Warehouse', 'warehouse', 'Warehouse', 'bar'),
            self._breakdown(rows, 'Receipts by Source', 'source_type', 'Receipt Source', 'donut'),
            table_section(
                header='Goods Receipt Register — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={key: 'sum' for key in
                        ('received_qty', 'accepted_qty', 'rejected_qty', 'base_cost',
                         'transport_cost', 'load_unload_cost', 'landed_value')},
                empty_text='No goods receipts in the selected period.',
            ),
            note_section(
                'Base Cost is quantity × the receipt unit cost. Transport and Load/Unload are the '
                'proportional share of the receipt\'s freight and handling allocated to that line, '
                'and Landed Value is the sum of the three — the amount actually capitalised into '
                f'inventory. Over this period add-on costs added {uplift:,.2f}% to base cost. '
                'Rejected quantity is what QC turned away; it is received but never lands in '
                'available stock. Reversed receipts are excluded.',
                header='Landed cost and what it includes',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        if warehouse:
            sub_title = f'{warehouse.name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
