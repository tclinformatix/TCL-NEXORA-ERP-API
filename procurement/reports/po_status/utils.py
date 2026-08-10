"""
A1 — PO Status & Fulfilment.

Every purchase order with its lifecycle status, vendor, expected delivery and
ordered/received/billed value, so buying always knows what is open, partially
received or closed. ``PurchaseOrder.supplier`` is nullable on the RFQ/CS path
before award — handled via ``domain.vendor_name``.
"""

from django.db.models import Count, DecimalField, ExpressionWrapper, F, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.utils.timezone import localtime, now

from ..base import (
    FMT_DATE, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseProcurementReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, table_section,
)
from ..base.domain import vendor_name

MAX_ROWS = 4000

DETAIL_COLUMNS = [
    column('po_no', 'PO No', width=1.3, excel_width=22),
    column('vendor', 'Vendor', width=1.5, excel_width=26),
    column('status', 'Status', width=1.1, align='center', excel_width=18),
    column('created_at', 'Created', FMT_DATE, width=0.9),
    column('expected_delivery_date', 'Expected Delivery', FMT_DATE, width=1.0),
    column('ordered_value', 'Ordered Value', FMT_MONEY, width=1.1),
    column('received_pct', 'Received %', FMT_PERCENT, width=0.9,
           formula='=IF({ordered_qty}=0,0,{received_qty}/{ordered_qty}*100)'),
    column('billed_pct', 'Billed %', FMT_PERCENT, width=0.9,
           formula='=IF({ordered_qty}=0,0,{billed_qty}/{ordered_qty}*100)'),
    column('ordered_qty', 'Ordered Qty', FMT_NUMBER, width=0.9),
    column('received_qty', 'Received Qty', FMT_NUMBER, width=0.9),
    column('days_open', 'Days Open', FMT_NUMBER, width=0.8),
]


class POStatusReport(BaseProcurementReport):

    REPORT_NAME = 'PO Status & Fulfilment'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'PO Status'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        vendor = ctx.resolve_vendor(params, company)
        project = ctx.resolve_project(params, company)
        date_from, date_to = ctx.date_range(params, default_days=90)
        basis = ctx.po_date_basis(params)
        statuses = ctx.po_status_filter(params)
        search = (params.get('search') or '').strip()

        pos = ctx.base_po_queryset(company).filter(status__in=statuses)
        if vendor:
            pos = pos.filter(supplier=vendor)
        if project:
            pos = pos.filter(line_items__tagged_requisition_line__requisition__project=project).distinct()
        basis_field = ctx.po_date_basis_field(basis)
        pos = pos.filter(**{f'{basis_field}__gte': date_from, f'{basis_field}__lte': date_to})
        if search:
            pos = pos.filter(Q(po_no__icontains=search) | Q(remarks__icontains=search))

        line_value = ExpressionWrapper(
            F('line_items__ordered_quantity') * F('line_items__unit_price') * F('exchange_rate'),
            output_field=DecimalField(max_digits=20, decimal_places=3),
        )
        pos = pos.annotate(
            ordered_qty=Coalesce(Sum('line_items__ordered_quantity'), Value(ZERO)),
            received_qty=Coalesce(Sum('line_items__received_quantity'), Value(ZERO)),
            billed_qty=Coalesce(Sum('line_items__billed_quantity'), Value(ZERO)),
            ordered_value=Coalesce(Sum(line_value), Value(ZERO)),
        )

        totals = pos.aggregate(
            ordered_value=Coalesce(Sum(line_value), Value(ZERO)),
            po_count=Count('id', distinct=True),
        )

        today = localtime(now()).date()
        rows = []
        truncated_count = pos.count()
        for po in pos.order_by('-created_at')[:MAX_ROWS]:
            days_open = (today - po.created_at.date()).days if po.status not in (
                'CLOSED', 'CANCELLED', 'REJECTED') else None
            rows.append({
                'po_no': po.po_no,
                'vendor': vendor_name(po),
                'status': po.get_status_display(),
                'created_at': po.created_at,
                'expected_delivery_date': po.expected_delivery_date,
                'ordered_value': po.ordered_value,
                'ordered_qty': po.ordered_qty,
                'received_qty': po.received_qty,
                'billed_qty': po.billed_qty,
                'days_open': days_open if days_open is not None else '—',
            })
        truncated = truncated_count > len(rows)

        by_status = list(
            pos.values('status').annotate(
                count=Count('id', distinct=True),
                value=Coalesce(Sum(line_value), Value(ZERO)),
            ).order_by('-value')
        )
        status_labels = dict(POStatusReport._status_choices())
        for row in by_status:
            row['status_label'] = status_labels.get(row['status'], row['status'])

        overdue_count = pos.filter(
            expected_delivery_date__lt=today,
        ).exclude(status__in=('CLOSED', 'CANCELLED', 'REJECTED')).count()

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} ({basis.replace("_", " ").title()} Date)',
            'vendor': vendor.supplier_name if vendor else 'All Vendors',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'status_filter': ', '.join(statuses) if params.get('status') else 'Committed statuses',
        }
        if truncated:
            info['note'] = f'Showing the first {MAX_ROWS:,} of {truncated_count:,} matching purchase orders.'

        sections = [
            cards_section([
                card('Purchase Orders', fmt_int(totals['po_count']), color='primary', fmt='int'),
                card('Total Ordered Value', fmt_number(totals['ordered_value']), color='info',
                     excel_sum='ordered_value'),
                card('Overdue (Expected Delivery Passed)', fmt_int(overdue_count), color='danger', fmt='int'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Status',
                rows=by_status,
                columns=[
                    column('status_label', 'Status', width=1.5, excel_width=22),
                    column('count', 'POs', FMT_NUMBER, width=0.8),
                    column('value', 'Value', FMT_MONEY, width=1.2),
                ],
                chart=chart('donut', 'status_label', 'value', title='Value by Status'),
                share_column='value',
                totals={'count': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Purchase Order Status — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'ordered_value': 'sum', 'ordered_qty': 'sum', 'received_qty': 'sum', 'billed_qty': 'sum'},
                empty_text='No purchase orders match the selected filters.',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}

    @staticmethod
    def _status_choices():
        from procurement.purchase_order.models import PurchaseOrderStatusChoices
        return PurchaseOrderStatusChoices.choices
