"""
D2 — Requisition -> Purchase Order Traceability.

Every requisition line traced to the purchase order raised for it, via
``PurchaseOrderLineItems.tagged_requisition_line`` — the authoritative link
(see ``reports.base.domain``, trap 3). In-flight POs (``DRAFT`` /
``PENDING_APPROVAL``) are shown but flagged ``counts_towards_fulfilment=False``,
matching ``procurement_link.purchase_orders_for_requisition``.
"""

from procurement.purchase_order.models import PurchaseOrderLineItems
from requisition_management.utils.fulfilment_sync import _ORDERED_PO_STATUSES

from ..base import (
    FMT_MONEY, FMT_NUMBER, BaseRequisitionReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, table_section,
)
from ..catalogue.registry import window_days
from ..base.domain import scope_to_company

DETAIL_COLUMNS = [
    column('requisition_no', 'Requisition No', width=1.3, excel_width=22),
    column('item', 'Item', width=1.5, excel_width=26),
    column('raise_no', 'Raise No', width=1.2, excel_width=20),
    column('po_no', 'PO No', width=1.2, excel_width=20),
    column('vendor', 'Vendor', width=1.4, excel_width=24),
    column('po_status', 'PO Status', width=1.0, align='center', excel_width=16),
    column('ordered_qty', 'Ordered Qty', FMT_NUMBER, width=1.0),
    column('received_qty', 'Received Qty', FMT_NUMBER, width=1.0),
    column('line_total', 'Line Value', FMT_MONEY, width=1.1),
    column('counts', 'Committed', width=0.9, align='center', excel_width=12),
]


class POTraceabilityReport(BaseRequisitionReport):

    REPORT_NAME = 'Requisition -> Purchase Order Traceability'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'PO Traceability'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        date_from, date_to = ctx.date_range(params, default_days=window_days('po-traceability'))
        po_status = params.get('po_status')
        vendor_id = params.get('vendor')

        po_lines = (scope_to_company(PurchaseOrderLineItems.objects.all(), company)
                   .filter(tagged_requisition_line__isnull=False,
                           purchase_order__created_at__date__gte=date_from,
                           purchase_order__created_at__date__lte=date_to)
                   .select_related('purchase_order', 'purchase_order__supplier',
                                   'purchase_order__requisition',
                                   'tagged_requisition_line', 'tagged_requisition_line__requisition',
                                   'tagged_requisition_line__requisition__project', 'item'))
        if project:
            po_lines = po_lines.filter(tagged_requisition_line__requisition__project=project)
        if po_status:
            po_lines = po_lines.filter(purchase_order__status=po_status)
        if vendor_id:
            po_lines = po_lines.filter(purchase_order__supplier_id=vendor_id)

        rows = []
        total_value = ZERO
        committed_value = ZERO
        for pl in po_lines:
            req_line = pl.tagged_requisition_line
            req = req_line.requisition
            po = pl.purchase_order
            raise_record = po.requisition
            counts = po.status in _ORDERED_PO_STATUSES
            line_value = (pl.ordered_quantity or ZERO) * (pl.unit_price or ZERO)
            total_value += line_value
            if counts:
                committed_value += line_value
            rows.append({
                'requisition_no': req.requisition_no,
                'item': pl.item.name,
                'raise_no': getattr(raise_record, 'raise_no', None) or '—',
                'po_no': po.po_no,
                'vendor': getattr(po.supplier, 'supplier_name', None) or '—',
                'po_status': po.get_status_display(),
                'ordered_qty': pl.ordered_quantity,
                'received_qty': pl.received_quantity,
                'line_total': line_value,
                'counts': 'Yes' if counts else 'No',
            })

        by_status = {}
        for row in rows:
            entry = by_status.setdefault(row['po_status'], {'status': row['po_status'], 'lines': 0, 'value': ZERO})
            entry['lines'] += 1
            entry['value'] += row['line_total']

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} (PO Created Date)',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'po_status': po_status or 'All Statuses',
        }

        sections = [
            cards_section([
                card('PO Lines', fmt_int(len(rows)), color='primary'),
                card('Total Value', fmt_number(total_value), color='info', excel_sum='line_total'),
                card('Committed Value', fmt_number(committed_value), color='success'),
            ]),
            info_section(info),
            breakdown_section(
                header='By PO Status',
                rows=sorted(by_status.values(), key=lambda r: -r['value']),
                columns=[column('status', 'Status', width=1.4, excel_width=20),
                        column('lines', 'Lines', width=0.8),
                        column('value', 'Value', FMT_MONEY, width=1.1)],
                chart=chart('donut', 'status', 'value', title='Value by PO Status'),
                totals={'lines': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Requisition -> PO Traceability — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'ordered_qty': 'sum', 'received_qty': 'sum', 'line_total': 'sum'},
                empty_text='No purchase order lines are traced to a requisition in this period.',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
