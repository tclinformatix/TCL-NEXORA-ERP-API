"""
C2 — Delivery Challan List.

There is no ``DeliveryChallan`` model in this ERP — only
``GoodsReceiptNote.challan_no`` (a unique, nullable CharField, populated for
PO receipts and always NULL for ``REQUISITION_GENERAL`` receipts). This
report is therefore every GRN header carrying a challan number, one row per
GRN (not per line) — the closest equivalent of an inward-delivery register
this data model supports.
"""

from ..base import (
    FMT_DATE, FMT_MONEY, FMT_NUMBER, BaseProcurementReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, table_section,
)
from ..base.domain import scope_to_company, vendor_name

MAX_ROWS = 4000

DETAIL_COLUMNS = [
    column('challan_no', 'Challan No', width=1.3, excel_width=22),
    column('grn_no', 'GRN No', width=1.2, excel_width=20),
    column('vendor', 'Vendor', width=1.4, excel_width=24),
    column('po_no', 'PO No', width=1.2, excel_width=20),
    column('warehouse', 'Warehouse', width=1.2, excel_width=20),
    column('receive_date', 'Receive Date', FMT_DATE, width=0.9),
    column('line_count', 'Lines', FMT_NUMBER, width=0.7),
    column('received_qty', 'Received Qty', FMT_NUMBER, width=0.9),
    column('accepted_qty', 'Accepted Qty', FMT_NUMBER, width=0.9),
    column('rejected_qty', 'Rejected Qty', FMT_NUMBER, width=0.9),
    column('landed_value', 'Landed Value (Base)', FMT_MONEY, width=1.1),
    column('status', 'GRN Status', width=1.0, align='center', excel_width=16),
]


class DeliveryChallanReport(BaseProcurementReport):

    REPORT_NAME = 'Delivery Challan List'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Delivery Challans'

    def build(self, params):
        from django.db.models import Count, Q, Sum, Value
        from django.db.models.functions import Coalesce

        from inventory_management.manage_material_recieve.models import GoodsReceiptNote

        ctx = self.ctx
        company = ctx.resolve_company(params)
        vendor = ctx.resolve_vendor(params, company)
        warehouse = ctx.resolve_warehouse(params, company)
        date_from, date_to = ctx.date_range(params, default_days=90)
        basis = ctx.grn_date_basis(params)
        grn_status = params.get('grn_status')
        search = (params.get('search') or '').strip()

        grns = scope_to_company(GoodsReceiptNote.objects.all(), company).filter(
            challan_no__isnull=False,
        ).select_related('warehouse', 'purchase_order', 'purchase_order__supplier').annotate(
            line_count=Count('line_items', distinct=True),
            received_qty=Coalesce(Sum('line_items__received_quantity'), Value(ZERO)),
            accepted_qty=Coalesce(Sum('line_items__accepted_quantity'), Value(ZERO)),
            rejected_qty=Coalesce(Sum('line_items__rejected_quantity'), Value(ZERO)),
        )
        basis_field = ctx.grn_date_basis_field(basis)
        grns = grns.filter(**{f'{basis_field}__gte': date_from, f'{basis_field}__lte': date_to})
        if vendor:
            grns = grns.filter(purchase_order__supplier=vendor)
        if warehouse:
            grns = grns.filter(warehouse=warehouse)
        if grn_status:
            grns = grns.filter(status=grn_status)
        if search:
            grns = grns.filter(Q(challan_no__icontains=search) | Q(grn_no__icontains=search))

        total_count = grns.count()
        rows = []
        by_vendor = {}
        totals = {'received_qty': ZERO, 'accepted_qty': ZERO, 'rejected_qty': ZERO, 'landed_value': ZERO}

        for grn in grns.order_by('-receive_date')[:MAX_ROWS]:
            landed = (grn.grn_value_base or ZERO)
            v_name = vendor_name(grn.purchase_order) if grn.purchase_order_id else '— (no purchase order)'
            rows.append({
                'challan_no': grn.challan_no,
                'grn_no': grn.grn_no,
                'vendor': v_name,
                'po_no': getattr(grn.purchase_order, 'po_no', None) or '—',
                'warehouse': grn.warehouse.name,
                'receive_date': grn.receive_date,
                'line_count': grn.line_count,
                'received_qty': grn.received_qty,
                'accepted_qty': grn.accepted_qty,
                'rejected_qty': grn.rejected_qty,
                'landed_value': landed,
                'status': grn.get_status_display(),
            })
            for key in totals:
                totals[key] += rows[-1].get(key) or ZERO
            v_entry = by_vendor.setdefault(v_name, {'vendor': v_name, 'challans': 0, 'value': ZERO})
            v_entry['challans'] += 1
            v_entry['value'] += landed

        truncated = total_count > len(rows)

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} ({basis.title()} Date)',
            'vendor': vendor.supplier_name if vendor else 'All Vendors',
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
        }
        if truncated:
            info['note'] = f'Showing the first {MAX_ROWS:,} of {total_count:,} matching challans.'

        sections = [
            cards_section([
                card('Challans Received', fmt_int(len(rows)), color='primary', fmt='int'),
                card('Received Qty', fmt_number(totals['received_qty']), color='info', excel_sum='received_qty'),
                card('Rejected Qty', fmt_number(totals['rejected_qty']), color='danger',
                     excel_sum='rejected_qty'),
                card('Total Landed Value', fmt_number(totals['landed_value']), color='success',
                     excel_sum='landed_value'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Vendor',
                rows=sorted(by_vendor.values(), key=lambda r: -r['value']),
                columns=[
                    column('vendor', 'Vendor', width=1.6, excel_width=26),
                    column('challans', 'Challans', FMT_NUMBER, width=1.0),
                    column('value', 'Value', FMT_MONEY, width=1.2),
                ],
                chart=chart('donut', 'vendor', 'value', title='Value by Vendor'),
                share_column='value',
                totals={'challans': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Delivery Challan List — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'received_qty': 'sum', 'accepted_qty': 'sum', 'rejected_qty': 'sum',
                       'landed_value': 'sum'},
                empty_text='No delivery challans match the selected filters.',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
