"""
A2 — Requisition Line Item Register.

One row per requisition line, flat (no grouping) — the Excel-pivot workhorse.
Every field a requisition line carries: budget snapshot and all four
fulfilment axes (order / receive / issue / transfer), plus enough header
context (project, requester, status) to pivot without a second lookup.
"""

from django.db.models import Count, Q, Sum, Value
from django.db.models.functions import Coalesce

from requisition_management.models import Requisition, RequisitionLineItem

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_NUMBER, BaseRequisitionReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, note_section, table_section, truthy,
)
from ..catalogue.registry import window_days

MAX_ROWS = 6000

ITEM_TYPE_LABELS = {'BUDGETED_BOQ_ITEMS': 'Budgeted BOQ', 'GENERAL_ITEMS': 'General'}

DETAIL_COLUMNS = [
    column('requisition_no', 'Requisition No', width=1.3, excel_width=22),
    column('date', 'Date', FMT_DATE, width=0.9),
    column('project', 'Project', width=1.4, excel_width=22),
    column('cost_center', 'Cost Center', width=1.1, excel_width=18),
    column('status', 'Status', width=0.9, align='center', excel_width=14),
    column('priority', 'Priority', width=0.8, align='center', excel_width=12),
    column('requester', 'Requester', width=1.1, excel_width=18),
    column('division', 'Division', width=1.1, excel_width=18),
    column('type', 'Type', width=0.9, align='center', excel_width=14),
    column('product', 'Product', width=1.5, excel_width=26),
    column('sku', 'SKU', width=0.8, excel_width=14),
    column('category', 'Category', width=1.0, excel_width=18),
    column('unit', 'Unit', width=0.5, align='center', excel_width=8),
    column('req_qty', 'Req. Qty', FMT_NUMBER, width=0.9),
    column('unit_price', 'Unit Price', FMT_MONEY, width=0.9),
    column('price', 'Price', FMT_MONEY, width=1.0),
    column('total_req_qty', 'Total Req. Qty', FMT_NUMBER, width=1.0),
    column('remaining_qty', 'Remaining Qty', FMT_NUMBER, width=1.0),
    column('ordered_qty', 'Ordered Qty', FMT_NUMBER, width=0.9),
    column('received_qty', 'Received Qty', FMT_NUMBER, width=0.9),
    column('issued_qty', 'Issued Qty', FMT_NUMBER, width=0.9),
    column('transferred_qty', 'Transferred Qty', FMT_NUMBER, width=0.9),
    column('order_status', 'Order Status', width=1.0, align='center', excel_width=16),
    column('receive_status', 'Receive Status', width=1.0, align='center', excel_width=16),
    column('remarks', 'Remarks', width=1.2, excel_width=22),
]


def _row(line):
    req = line.requisition
    sub_category = line.requisition_item.sub_category
    category = sub_category.category if sub_category else None
    return {
        'requisition_no': req.requisition_no,
        'date': req.created_at.date() if req.created_at else None,
        'project': req.project.short_name or req.project.project_name,
        'cost_center': req.cost_center.cost_center_name if req.cost_center_id else '—',
        'status': req.get_requisition_status_display(),
        'priority': req.get_priority_display(),
        'requester': getattr(req.requested_by, 'employee_full_name', None) or '—',
        'division': line.project_work.project_work_name if line.project_work_id else '—',
        'type': ITEM_TYPE_LABELS.get(line.requisition_item_type, line.requisition_item_type),
        'product': line.requisition_item.name,
        'sku': line.requisition_item.sku,
        'category': category.name if category else '—',
        'unit': getattr(line.unit, 'symbol', None) or getattr(line.unit, 'name', ''),
        'req_qty': line.requisition_quantity or ZERO,
        'unit_price': line.unit_price or ZERO,
        'price': line.line_total or ZERO,
        'total_req_qty': line.total_committed_quantity_on_requisition_date,
        'remaining_qty': line.remaining_quantity_on_requisition_date,
        'ordered_qty': line.ordered_quantity or ZERO,
        'received_qty': line.received_quantity or ZERO,
        'issued_qty': line.issued_quantity or ZERO,
        'transferred_qty': line.transferred_quantity or ZERO,
        'order_status': line.get_order_status_display(),
        'receive_status': line.get_receive_status_display(),
        'remarks': line.requisition_remarks or '',
    }


class LineItemRegisterReport(BaseRequisitionReport):

    REPORT_NAME = 'Requisition Line Item Register'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Line Item Register'

    def _lines_queryset(self, params, company):
        ctx = self.ctx
        project = ctx.resolve_project(params, company)
        cost_center = ctx.resolve_cost_center(params, company)
        item_category = ctx.resolve_item_category(params, company)
        statuses = ctx.status_filter(params)
        basis = ctx.date_basis(params)
        date_from, date_to = ctx.date_range(params, default_days=window_days('line-item-register'))

        requisitions = ctx.base_queryset(company).filter(requisition_status__in=statuses)
        if project:
            requisitions = requisitions.filter(project=project)
        if cost_center:
            requisitions = requisitions.filter(cost_center=cost_center)

        basis_field = {
            'created': 'created_at__date', 'submitted': 'submitted_at__date',
            'approved': 'requisition_approval_date__date', 'required_by': 'required_by_date',
        }[basis]
        requisitions = requisitions.filter(**{f'{basis_field}__gte': date_from,
                                              f'{basis_field}__lte': date_to})

        search = (params.get('search') or '').strip()
        if search:
            requisitions = requisitions.filter(
                Q(requisition_no__icontains=search) | Q(remarks__icontains=search))

        lines = (RequisitionLineItem.objects
                .filter(requisition__in=requisitions)
                .select_related(
                    'requisition', 'requisition__project', 'requisition__cost_center',
                    'requisition__requested_by', 'project_work', 'unit',
                    'requisition_item', 'requisition_item__sub_category__category',
                )
                .order_by('requisition__created_at', 'requisition__requisition_no', 'line_no'))

        if item_category:
            lines = lines.filter(requisition_item__sub_category__category=item_category)
        item_type = params.get('item_type')
        if item_type:
            lines = lines.filter(requisition_item_type=item_type)

        return lines, project, cost_center, item_category, date_from, date_to, basis

    def build(self, params):
        company = self.ctx.resolve_company(params)
        (lines, project, cost_center, item_category, date_from, date_to,
         basis) = self._lines_queryset(params, company)

        totals = lines.aggregate(
            req_lines=Count('id'),
            requisitions=Count('requisition', distinct=True),
            value=Coalesce(Sum('line_total'), Value(ZERO)),
        )

        line_list = list(lines[:MAX_ROWS])
        truncated = totals['req_lines'] > len(line_list)
        rows = [_row(line) for line in line_list]

        by_status = (lines.values('requisition__requisition_status')
                    .annotate(value=Coalesce(Sum('line_total'), Value(ZERO)), n=Count('id'))
                    .order_by('-value'))
        by_type = (lines.values('requisition_item_type')
                  .annotate(value=Coalesce(Sum('line_total'), Value(ZERO)), n=Count('id'))
                  .order_by('-value'))

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} ({basis.replace("_", " ").title()} Date)',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'cost_center': cost_center.cost_center_name if cost_center else 'All Cost Centers',
            'item_category': item_category.name if item_category else 'All Categories',
            'draft_requisitions': 'Included' if truthy(params.get('include_draft')) else 'Excluded',
            'search': params.get('search') or '—',
        }
        if truncated:
            info['note'] = (f'Showing the first {fmt_int(MAX_ROWS)} lines — narrow the filters or use '
                            'the Excel export for the full set.')

        sections = [
            cards_section([
                card('Requisitions', fmt_int(totals['requisitions']), color='primary', fmt=FMT_INT),
                card('Line Items', fmt_int(totals['req_lines']), color='info', fmt=FMT_INT),
                card('Total Value', fmt_number(totals['value']), color='success', excel_sum='price'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Status',
                rows=[{'status': dict(Requisition.REQUISITION_STATUS).get(
                          r['requisition__requisition_status'], r['requisition__requisition_status']),
                      'lines': r['n'], 'value': r['value']} for r in by_status],
                columns=[column('status', 'Status', width=1.4, excel_width=20),
                        column('lines', 'Lines', FMT_INT, width=0.8),
                        column('value', 'Value', FMT_MONEY, width=1.1)],
                chart=chart('donut', 'status', 'value', title='Value by Status'),
                totals={'lines': 'sum', 'value': 'sum'},
            ),
            breakdown_section(
                header='By Item Type',
                rows=[{'type': ITEM_TYPE_LABELS.get(r['requisition_item_type'], r['requisition_item_type']),
                      'lines': r['n'], 'value': r['value']} for r in by_type],
                columns=[column('type', 'Item Type', width=1.4, excel_width=20),
                        column('lines', 'Lines', FMT_INT, width=0.8),
                        column('value', 'Value', FMT_MONEY, width=1.1)],
                chart=chart('donut', 'type', 'value', title='Value by Item Type'),
                totals={'lines': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Line Item Register — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'req_qty': 'sum', 'price': 'sum', 'ordered_qty': 'sum',
                       'received_qty': 'sum', 'issued_qty': 'sum', 'transferred_qty': 'sum'},
                empty_text='No requisition lines match the selected filters.',
            ),
            note_section(
                'Total Req. Qty and Remaining Qty are BOQ budget snapshots taken at the last status '
                'transition — blank for General items, which are never tracked against a BOQ line.',
                header='Reading this register',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        if project:
            sub_title = f'{project.short_name or project.project_name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
