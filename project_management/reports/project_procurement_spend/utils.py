"""
C3 — Project Procurement Spend.

The purchase chain for the project: orders placed, goods received and vendor
bills raised, by vendor and item category, with what is still owed at each stage.

The attribution gap
-------------------
Procurement carries no project foreign key. A purchase order reaches a project
only through ``requisition → RequisitionRaisedForPO → Requisition.project``, so a
free-form PO raised without a requisition **cannot be attributed to any
project**. Those are counted and reported in the parameters rather than silently
omitted: a procurement total that quietly excludes them would not reconcile to
the procurement module's own reports.
"""

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseProjectReport,
    ZERO, breakdown_section, card, cards_section, chart, column, dec, fmt_date,
    fmt_int, fmt_number, group_row, info_section, note_section, pct,
    period_series, project_scope, subtotal_row, table_section, top_n,
)
from ..catalogue.registry import window_days

DETAIL_COLUMNS = [
    column('po_no', 'PO No', width=1.1, excel_width=18),
    column('date', 'Date', FMT_DATE, width=0.9, excel_width=13),
    column('status', 'Status', width=1.0, align='center', excel_width=16),
    column('item', 'Item', width=1.9, excel_width=30),
    column('category', 'Category', width=1.2, excel_width=20),
    column('ordered_qty', 'Ordered', FMT_NUMBER, width=0.9),
    column('received_qty', 'Received', FMT_NUMBER, width=0.9),
    column('billed_qty', 'Billed', FMT_NUMBER, width=0.9),
    column('unit_price', 'Unit Price', FMT_MONEY, width=1.0),
    column('line_total', 'Order Value', FMT_MONEY, width=1.2),
    column('received_pct', '% Received', FMT_PERCENT, width=0.9,
           formula='=IF({ordered_qty}=0,0,{received_qty}/{ordered_qty}*100)'),
]


class ProjectProcurementSpendReport(BaseProjectReport):

    REPORT_NAME = 'Project Procurement Spend'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Procurement Spend'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        date_from, date_to = ctx.date_range(
            params, default_days=window_days('project-procurement-spend'))
        vendor = ctx.resolve_vendor(params, company)
        item_category = ctx.resolve_item_category(params, company)
        search = ctx.search(params)

        lines = project_scope.purchase_order_lines(
            company, project, date_from=date_from, date_to=date_to, vendor=vendor)
        lines = lines.order_by('purchase_order__supplier__supplier_name',
                               'purchase_order__po_no')

        rows, totals, flat = self._banded(list(lines), item_category, search)

        bills = project_scope.vendor_bills(company, project, date_from, date_to)
        if vendor is not None:
            bills = bills.filter(supplier=vendor)
        billed_value = sum((dec(b.total_payable_base) for b in bills), ZERO)

        unattributed = project_scope.unattributed_purchase_orders(
            company, date_from, date_to)

        by_vendor = self._group(flat, 'vendor')
        by_category = self._group(flat, 'category')
        trend = period_series(lines, 'purchase_order__created_at',
                              {'value': 'line_total'}, period='month')

        sections = [
            cards_section([
                card('Order Lines', fmt_int(len(flat)), color='primary', fmt=FMT_INT),
                card('Ordered Value', fmt_number(totals['line_total']),
                     color='info', excel_sum='line_total'),
                card('Billed Value', fmt_number(billed_value), color='warning'),
                card('Vendors', fmt_int(len(by_vendor)), color='primary', fmt=FMT_INT),
                card('Received', fmt_number(pct(totals['received_qty'],
                                                totals['ordered_qty'])),
                     color='success', fmt=FMT_PERCENT),
            ]),
            info_section({
                'company': company.company_name,
                'project': (f'{project.project_name} ({project.project_code})'
                            if project else 'All projects'),
                'vendor': vendor.supplier_name if vendor else 'All vendors',
                'item_category': item_category.name if item_category else 'All categories',
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'unattributable_orders': (
                    f'{unattributed.count()} purchase order(s) raised without a '
                    f'requisition and therefore not attributable to any project'),
                'search': search or '—',
            }),
            breakdown_section(
                header='Spend by Vendor',
                rows=top_n(by_vendor, 'line_total', limit=12),
                columns=[
                    column('vendor', 'Vendor', width=1.9, excel_width=30),
                    column('line_total', 'Ordered Value', FMT_MONEY, width=1.3),
                ],
                chart=chart('donut', 'vendor', 'line_total', title='Spend by Vendor'),
                share_column='line_total',
                totals={'line_total': 'sum'},
                empty_text='No purchase order for the selected filters.',
            ),
            breakdown_section(
                header='Spend by Item Category',
                rows=top_n(by_category, 'line_total', limit=12),
                columns=[
                    column('category', 'Item Category', width=1.9, excel_width=30),
                    column('line_total', 'Ordered Value', FMT_MONEY, width=1.3),
                ],
                chart=chart('bar', 'category', 'line_total', title='Spend by Category'),
                share_column='line_total',
                totals={'line_total': 'sum'},
                empty_text='No purchase order for the selected filters.',
            ),
            breakdown_section(
                header='Ordering by Month',
                rows=trend,
                columns=[
                    column('period', 'Month', width=1.2, excel_width=18),
                    column('value', 'Ordered Value', FMT_MONEY, width=1.4),
                ],
                chart=chart('line', 'period', 'value', title='Monthly Ordering'),
                totals={'value': 'sum'},
                empty_text='No purchase order in the selected period.',
            ),
            table_section(
                header='Purchase Order Lines — by Vendor',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'ordered_qty': 'sum', 'received_qty': 'sum',
                        'billed_qty': 'sum', 'line_total': 'sum'},
                grouped=True,
                empty_text='No purchase order line for the selected filters.',
            ),
            note_section(
                'A purchase order reaches a project only through its requisition, so an '
                'order raised without one cannot be attributed to any project; the count '
                'of those is given in the parameters above rather than being quietly '
                'dropped, so this report can be reconciled against the procurement '
                'module\'s own totals. Billed value comes from vendor bills in base '
                'currency and will lag ordered value while invoices are still being '
                'matched.',
                header='How a purchase reaches a project',
            ),
        ]

        scope = project.project_name if project else 'All projects'
        return {
            'company': company,
            'sub_title': f'{scope} — {fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }

    # ── helpers ─────────────────────────────────────────────────────────────

    @classmethod
    def _banded(cls, lines, item_category, search):
        rows, flat = [], []
        totals = {'ordered_qty': ZERO, 'received_qty': ZERO, 'billed_qty': ZERO,
                  'line_total': ZERO}
        current_vendor = None
        vendor_totals = None
        vendor_label = ''

        def close():
            if vendor_totals is not None:
                rows.append(subtotal_row(f'Total — {vendor_label}',
                                         dict(vendor_totals), level=0))

        for line in lines:
            order = line.purchase_order
            item = line.item.name if line.item_id else '—'
            category = (line.item.sub_category.category.name
                        if line.item_id and line.item.sub_category_id else '—')
            if item_category is not None and (
                    not line.item_id or not line.item.sub_category_id
                    or line.item.sub_category.category_id != item_category.pk):
                continue
            if search and search.lower() not in f'{order.po_no} {item}'.lower():
                continue

            vendor = order.supplier.supplier_name if order.supplier_id else '—'
            if vendor != current_vendor:
                close()
                current_vendor = vendor
                vendor_label = vendor
                vendor_totals = {'ordered_qty': ZERO, 'received_qty': ZERO,
                                 'billed_qty': ZERO, 'line_total': ZERO}
                rows.append(group_row(vendor, level=0))

            row = cls._row(line, order, item, category, vendor)
            rows.append(row)
            flat.append(row)
            for key in totals:
                totals[key] += row[key]
                vendor_totals[key] += row[key]

        close()
        if rows:
            rows.append(subtotal_row('Grand Total', dict(totals), level=0, grand=True))
        return rows, totals, flat

    @staticmethod
    def _row(line, order, item, category, vendor):
        ordered_qty = dec(line.ordered_quantity)
        received_qty = dec(line.received_quantity)
        return {
            'po_no': order.po_no,
            'date': order.created_at.date() if order.created_at else None,
            'status': order.get_status_display(),
            'item': item,
            'category': category,
            'vendor': vendor,
            'ordered_qty': ordered_qty,
            'received_qty': received_qty,
            'billed_qty': dec(line.billed_quantity),
            'unit_price': dec(line.unit_price),
            'line_total': dec(line.line_total),
            'received_pct': pct(received_qty, ordered_qty),
        }

    @staticmethod
    def _group(rows, key):
        grouped = {}
        for row in rows:
            bucket = grouped.setdefault(row[key], {key: row[key], 'line_total': ZERO})
            bucket['line_total'] += row['line_total']
        return sorted(grouped.values(), key=lambda r: r['line_total'], reverse=True)
