"""
C1 — Goods Receipt vs Purchase Order.

Every GRN line (PO-sourced receipts only — ``po_line_item__isnull=False``)
against its purchase order: vendor, warehouse, ordered vs received vs
accepted vs rejected quantity, landed value and an on-time flag. Complements
``inventory_management.reports.grn_register``, which is warehouse-centric;
this is the PO-centric lens procurement asks for. GRN carries no company FK
(scoped via ``domain.GRN`` — the warehouse/PO union).
"""

from django.db.models import Q

from ..base import (
    FMT_DATE, FMT_MONEY, FMT_NUMBER, BaseProcurementReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, table_section,
)
from ..base.domain import scope_to_company, line_vendor_name, vendor_name

MAX_ROWS = 4000

DETAIL_COLUMNS = [
    column('grn_no', 'GRN No', width=1.2, excel_width=20),
    column('po_no', 'PO No', width=1.2, excel_width=20),
    column('vendor', 'Vendor', width=1.4, excel_width=24),
    column('warehouse', 'Warehouse', width=1.2, excel_width=20),
    column('item_name', 'Item', width=1.5, excel_width=26),
    column('receive_date', 'Receive Date', FMT_DATE, width=0.9),
    column('ordered_qty', 'Ordered Qty', FMT_NUMBER, width=0.9),
    column('received_qty', 'Received Qty', FMT_NUMBER, width=0.9),
    column('accepted_qty', 'Accepted Qty', FMT_NUMBER, width=0.9),
    column('rejected_qty', 'Rejected Qty', FMT_NUMBER, width=0.9),
    column('landed_value', 'Landed Value (Base)', FMT_MONEY, width=1.1),
    column('on_time', 'On Time', width=0.8, align='center', excel_width=10),
    column('status', 'GRN Status', width=1.0, align='center', excel_width=16),
]


class GoodsReceiptReport(BaseProcurementReport):

    REPORT_NAME = 'Goods Receipt vs Purchase Order'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Goods Receipt'

    def build(self, params):
        from inventory_management.manage_material_recieve.models import GoodsReceiptNoteLineItem

        ctx = self.ctx
        company = ctx.resolve_company(params)
        vendor = ctx.resolve_vendor(params, company)
        warehouse = ctx.resolve_warehouse(params, company)
        project = ctx.resolve_project(params, company)
        item_category = ctx.resolve_item_category(params, company)
        item_subcategory = ctx.resolve_item_subcategory(params, company)
        item = ctx.resolve_item(params, company)
        date_from, date_to = ctx.date_range(params, default_days=90)
        basis = ctx.grn_date_basis(params)
        grn_status = params.get('grn_status')

        lines = scope_to_company(GoodsReceiptNoteLineItem.objects.all(), company).filter(
            po_line_item__isnull=False,
        ).select_related(
            'grn', 'grn__warehouse', 'grn__purchase_order', 'grn__purchase_order__supplier',
            'po_line_item__challan__supplier',
            'po_line_item', 'po_line_item__item', 'po_line_item__item__sub_category__category',
        )
        basis_field = f"grn__{ctx.grn_date_basis_field(basis)}"
        lines = lines.filter(**{f'{basis_field}__gte': date_from, f'{basis_field}__lte': date_to})
        if vendor:
            # The shop on the receipt line counts too: an employee purchase has no
            # PO-level supplier, only per-line shops.
            lines = lines.filter(
                Q(grn__purchase_order__supplier=vendor)
                | Q(po_line_item__challan__supplier=vendor)
            )
        if warehouse:
            lines = lines.filter(grn__warehouse=warehouse)
        if project:
            lines = lines.filter(po_line_item__tagged_requisition_line__requisition__project=project)
        if item_category:
            lines = lines.filter(po_line_item__item__sub_category__category=item_category)
        if item_subcategory:
            lines = lines.filter(po_line_item__item__sub_category=item_subcategory)
        if item:
            lines = lines.filter(po_line_item__item=item)
        if grn_status:
            lines = lines.filter(grn__status=grn_status)

        total_count = lines.count()
        rows = []
        by_vendor = {}
        by_warehouse = {}
        totals = {'ordered_qty': ZERO, 'received_qty': ZERO, 'accepted_qty': ZERO,
                  'rejected_qty': ZERO, 'landed_value': ZERO}

        for line in lines.order_by('-grn__receive_date')[:MAX_ROWS]:
            grn = line.grn
            po = grn.purchase_order
            po_line = line.po_line_item
            rate = grn.transport_cost_exchange_rate or 1
            landed = (
                (line.received_quantity or ZERO) * (po_line.unit_price or ZERO) * (po.exchange_rate or 1)
                + (line.transport_cost or ZERO) * rate + (line.load_unload_cost or ZERO) * rate
            )
            on_time = bool(po.expected_delivery_date and grn.receive_date <= po.expected_delivery_date)
            v_name = line_vendor_name(po_line) if po_line is not None else vendor_name(po)
            w_name = grn.warehouse.name

            rows.append({
                'grn_no': grn.grn_no,
                'po_no': po.po_no,
                'vendor': v_name,
                'warehouse': w_name,
                'item_name': po_line.item.name,
                'receive_date': grn.receive_date,
                'ordered_qty': po_line.ordered_quantity or ZERO,
                'received_qty': line.received_quantity or ZERO,
                'accepted_qty': line.accepted_quantity or ZERO,
                'rejected_qty': line.rejected_quantity or ZERO,
                'landed_value': landed,
                'on_time': 'Yes' if on_time else 'No',
                'status': grn.get_status_display(),
            })
            for key in totals:
                totals[key] += rows[-1].get(key) or ZERO

            v_entry = by_vendor.setdefault(v_name, {'vendor': v_name, 'received_qty': ZERO, 'value': ZERO})
            v_entry['received_qty'] += line.received_quantity or ZERO
            v_entry['value'] += rows[-1]['landed_value']

            w_entry = by_warehouse.setdefault(w_name, {'warehouse': w_name, 'received_qty': ZERO, 'value': ZERO})
            w_entry['received_qty'] += line.received_quantity or ZERO
            w_entry['value'] += rows[-1]['landed_value']

        truncated = total_count > len(rows)

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} ({basis.title()} Date)',
            'vendor': vendor.supplier_name if vendor else 'All Vendors',
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
        }
        if truncated:
            info['note'] = f'Showing the first {MAX_ROWS:,} of {total_count:,} matching receipt lines.'

        sections = [
            cards_section([
                card('Receipt Lines', fmt_int(len(rows)), color='primary', fmt='int'),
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
                    column('received_qty', 'Received Qty', FMT_NUMBER, width=1.0),
                    column('value', 'Landed Value', FMT_MONEY, width=1.2),
                ],
                chart=chart('donut', 'vendor', 'value', title='Landed Value by Vendor'),
                share_column='value',
                totals={'received_qty': 'sum', 'value': 'sum'},
            ),
            breakdown_section(
                header='By Warehouse',
                rows=sorted(by_warehouse.values(), key=lambda r: -r['value']),
                columns=[
                    column('warehouse', 'Warehouse', width=1.6, excel_width=26),
                    column('received_qty', 'Received Qty', FMT_NUMBER, width=1.0),
                    column('value', 'Landed Value', FMT_MONEY, width=1.2),
                ],
                chart=chart('bar', 'warehouse', 'value', title='Landed Value by Warehouse'),
                totals={'received_qty': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Goods Receipt vs Purchase Order — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'ordered_qty': 'sum', 'received_qty': 'sum', 'accepted_qty': 'sum',
                       'rejected_qty': 'sum', 'landed_value': 'sum'},
                empty_text='No goods receipts match the selected filters.',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
