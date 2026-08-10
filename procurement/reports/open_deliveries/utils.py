"""
C3 — Open Deliveries & Delivery Forecast.

Purchase order lines where ``received_quantity < ordered_quantity`` on a
committed PO, bucketed by ``expected_delivery_date`` — Overdue / Due ≤7 Days /
Due 8-30 Days / Due 31-60 Days / Due 60+ Days — so warehouse capacity can be
planned against what is actually still coming in. Header-level date only:
one expected-delivery date per PO, not per line (documented in the note).
"""

from django.db.models import Count, DecimalField, ExpressionWrapper, F, Sum, Value
from django.db.models.functions import Coalesce
from django.utils.timezone import localtime, now

from ..base import (
    FMT_DATE, FMT_MONEY, FMT_NUMBER, BaseProcurementReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, note_section, table_section,
)
from ..base.domain import COMMITTED_PO_STATES, vendor_name

MAX_ROWS = 4000

BUCKETS = ['Overdue', 'Due ≤7 Days', 'Due 8-30 Days', 'Due 31-60 Days', 'Due 60+ Days']

DETAIL_COLUMNS = [
    column('po_no', 'PO No', width=1.2, excel_width=20),
    column('vendor', 'Vendor', width=1.4, excel_width=24),
    column('item_name', 'Item', width=1.5, excel_width=26),
    column('expected_delivery_date', 'Expected Delivery', FMT_DATE, width=1.0),
    column('bucket', 'Bucket', width=1.1, align='center', excel_width=18),
    column('pending_qty', 'Pending Qty', FMT_NUMBER, width=1.0),
    column('pending_value', 'Pending Value (Base)', FMT_MONEY, width=1.2),
]


def _bucket_for(days):
    if days < 0:
        return 'Overdue'
    if days <= 7:
        return 'Due ≤7 Days'
    if days <= 30:
        return 'Due 8-30 Days'
    if days <= 60:
        return 'Due 31-60 Days'
    return 'Due 60+ Days'


class OpenDeliveriesReport(BaseProcurementReport):

    REPORT_NAME = 'Open Deliveries & Delivery Forecast'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Open Deliveries'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        vendor = ctx.resolve_vendor(params, company)
        project = ctx.resolve_project(params, company)
        item_category = ctx.resolve_item_category(params, company)

        lines = ctx.base_po_line_queryset(company).filter(
            purchase_order__status__in=COMMITTED_PO_STATES,
        ).filter(received_quantity__lt=F('ordered_quantity'))
        if vendor:
            lines = lines.filter(purchase_order__supplier=vendor)
        if project:
            lines = lines.filter(tagged_requisition_line__requisition__project=project)
        if item_category:
            lines = lines.filter(item__sub_category__category=item_category)

        pending_value_expr = ExpressionWrapper(
            (F('ordered_quantity') - F('received_quantity')) * F('unit_price') * F('purchase_order__exchange_rate'),
            output_field=DecimalField(max_digits=20, decimal_places=3),
        )
        lines = lines.annotate(pending_value=pending_value_expr)

        totals = lines.aggregate(
            pending_qty=Coalesce(Sum(F('ordered_quantity') - F('received_quantity')), Value(ZERO)),
            pending_value=Coalesce(Sum(pending_value_expr), Value(ZERO)),
            po_count=Count('purchase_order', distinct=True),
        )

        today = localtime(now()).date()
        total_count = lines.count()
        rows = []
        bucket_totals = {b: {'bucket': b, 'lines': 0, 'value': ZERO} for b in BUCKETS}
        by_vendor = {}

        for line in lines.select_related('purchase_order__supplier', 'item').order_by(
            'purchase_order__expected_delivery_date')[:MAX_ROWS]:
            po = line.purchase_order
            days = (po.expected_delivery_date - today).days
            bucket = _bucket_for(days)
            pending_qty = (line.ordered_quantity or ZERO) - (line.received_quantity or ZERO)
            v_name = vendor_name(po)
            rows.append({
                'po_no': po.po_no,
                'vendor': v_name,
                'item_name': line.item.name,
                'expected_delivery_date': po.expected_delivery_date,
                'bucket': bucket,
                'pending_qty': pending_qty,
                'pending_value': line.pending_value or ZERO,
            })
            bucket_totals[bucket]['lines'] += 1
            bucket_totals[bucket]['value'] += rows[-1]['pending_value']
            v_entry = by_vendor.setdefault(v_name, {'vendor': v_name, 'lines': 0, 'value': ZERO})
            v_entry['lines'] += 1
            v_entry['value'] += rows[-1]['pending_value']

        truncated = total_count > len(rows)
        overdue_count = bucket_totals['Overdue']['lines']

        info = {
            'company': company.company_name,
            'as_of': fmt_date(today),
            'vendor': vendor.supplier_name if vendor else 'All Vendors',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'item_category': item_category.name if item_category else 'All Categories',
        }
        if truncated:
            info['note'] = f'Showing the first {MAX_ROWS:,} of {total_count:,} matching open lines.'

        sections = [
            cards_section([
                card('Open PO Lines', fmt_int(len(rows)), color='primary', fmt='int'),
                card('Overdue Lines', fmt_int(overdue_count), color='danger', fmt='int'),
                card('Pending Qty', fmt_number(totals['pending_qty']), color='info', excel_sum='pending_qty'),
                card('Pending Value', fmt_number(totals['pending_value']), color='warning',
                     excel_sum='pending_value'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Delivery Window',
                rows=list(bucket_totals.values()),
                columns=[
                    column('bucket', 'Window', width=1.4, excel_width=20),
                    column('lines', 'Lines', FMT_NUMBER, width=0.9),
                    column('value', 'Pending Value', FMT_MONEY, width=1.2),
                ],
                chart=chart('bar', 'bucket', 'value', title='Pending Value by Delivery Window'),
                totals={'lines': 'sum', 'value': 'sum'},
            ),
            breakdown_section(
                header='By Vendor',
                rows=sorted(by_vendor.values(), key=lambda r: -r['value']),
                columns=[
                    column('vendor', 'Vendor', width=1.6, excel_width=26),
                    column('lines', 'Lines', FMT_NUMBER, width=0.9),
                    column('value', 'Pending Value', FMT_MONEY, width=1.2),
                ],
                chart=chart('donut', 'vendor', 'value', title='Pending Value by Vendor'),
                share_column='value',
                totals={'lines': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Open Deliveries — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'pending_qty': 'sum', 'pending_value': 'sum'},
                empty_text='No open purchase order lines match the selected filters.',
            ),
            note_section(
                'Delivery window is computed against the purchase order\'s single header-level expected '
                'delivery date — there is no per-line delivery schedule in this ERP, so every open line on '
                'a PO falls into the same bucket.',
                header='How to read this report',
            ),
        ]

        sub_title = f'As at {fmt_date(today)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
