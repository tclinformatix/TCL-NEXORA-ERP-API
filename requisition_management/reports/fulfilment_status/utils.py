"""
D1 — Requisition Fulfilment Status.

Every line against all four fulfilment axes — ordered / received / issued /
transferred — with the pending quantity on each and whether the line is
genuinely delivered (``fulfilment_sync.line_is_delivered``: issued +
transferred >= requisition_quantity; material reaches site either way).
"""

from requisition_management.models import RequisitionLineItem
from requisition_management.utils.fulfilment_sync import line_is_delivered

from ..base import (
    FMT_INT, FMT_NUMBER, BaseRequisitionReport, ZERO,
    card, cards_section, column,
    fmt_date, fmt_int, fmt_number, info_section, table_section, truthy,
)
from ..catalogue.registry import window_days

DETAIL_COLUMNS = [
    column('requisition_no', 'Requisition No', width=1.3, excel_width=22),
    column('project', 'Project', width=1.3, excel_width=20),
    column('item', 'Item', width=1.5, excel_width=26),
    column('req_qty', 'Req. Qty', FMT_NUMBER, width=0.8),
    column('ordered_qty', 'Ordered', FMT_NUMBER, width=0.8),
    column('pending_order', 'Pend. Order', FMT_NUMBER, width=0.8),
    column('received_qty', 'Received', FMT_NUMBER, width=0.8),
    column('pending_receive', 'Pend. Receive', FMT_NUMBER, width=0.9),
    column('issued_qty', 'Issued', FMT_NUMBER, width=0.8),
    column('pending_issue', 'Pend. Issue', FMT_NUMBER, width=0.8),
    column('transferred_qty', 'Transferred', FMT_NUMBER, width=0.9),
    column('pending_transfer', 'Pend. Transfer', FMT_NUMBER, width=0.9),
    column('delivered', 'Delivered', width=0.8, align='center', excel_width=12),
]


class FulfilmentStatusReport(BaseRequisitionReport):

    REPORT_NAME = 'Requisition Fulfilment Status'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Fulfilment Status'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        date_from, date_to = ctx.date_range(params, default_days=window_days('fulfilment-status'))
        unfulfilled_only = truthy(params.get('unfulfilled_only'))

        requisitions = ctx.base_queryset(company).filter(
            requisition_status__in=['SUBMITTED', 'APPROVED', 'RECIEVED'],
            created_at__date__gte=date_from, created_at__date__lte=date_to)
        if project:
            requisitions = requisitions.filter(project=project)

        lines = (RequisitionLineItem.objects
                .filter(requisition__in=requisitions)
                .select_related('requisition', 'requisition__project', 'requisition_item'))

        for key, field in (('order_status', 'order_status'), ('receive_status', 'receive_status'),
                           ('issue_status', 'issue_status'), ('transfer_status', 'transfer_status')):
            value = params.get(key)
            if value:
                lines = lines.filter(**{field: value})

        rows = []
        fully = partial = not_started = 0
        value_outstanding = ZERO
        for line in lines:
            delivered = line_is_delivered(line)
            outstanding_qty = max(ZERO, (line.requisition_quantity or ZERO)
                                  - (line.issued_quantity or ZERO) - (line.transferred_quantity or ZERO))
            if delivered:
                fully += 1
            elif (line.issued_quantity or ZERO) + (line.transferred_quantity or ZERO) > ZERO:
                partial += 1
            else:
                not_started += 1
            value_outstanding += outstanding_qty * (line.unit_price or ZERO)

            if unfulfilled_only and delivered:
                continue

            rows.append({
                'requisition_no': line.requisition.requisition_no,
                'project': line.requisition.project.short_name or line.requisition.project.project_name,
                'item': line.requisition_item.name,
                'req_qty': line.requisition_quantity,
                'ordered_qty': line.ordered_quantity,
                'pending_order': line.get_pending_quantity(),
                'received_qty': line.received_quantity,
                'pending_receive': line.get_pending_receive_quantity(),
                'issued_qty': line.issued_quantity,
                'pending_issue': line.get_pending_issue_quantity(),
                'transferred_qty': line.transferred_quantity,
                'pending_transfer': line.get_pending_transfer_quantity(),
                'delivered': 'Yes' if delivered else 'No',
            })

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} (Created Date)',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'unfulfilled_only': 'Yes' if unfulfilled_only else 'No',
        }

        sections = [
            cards_section([
                card('Fully Delivered', fmt_int(fully), color='success', fmt=FMT_INT),
                card('Partial', fmt_int(partial), color='warning', fmt=FMT_INT),
                card('Not Started', fmt_int(not_started), color='danger', fmt=FMT_INT),
                card('Value Outstanding', fmt_number(value_outstanding), color='info'),
            ]),
            info_section(info),
            table_section(
                header='Fulfilment Status — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'req_qty': 'sum', 'ordered_qty': 'sum', 'received_qty': 'sum',
                       'issued_qty': 'sum', 'transferred_qty': 'sum'},
                empty_text='No requisition lines match the selected filters.',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
