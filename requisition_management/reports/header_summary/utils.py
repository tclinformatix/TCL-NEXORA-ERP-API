"""
A3 — Requisition Summary Register.

One row per requisition: dates, project, requester, priority, status, line
count, value, approval date, derived fulfilment status and the purchase
order numbers actually raised against it — resolved through
``PurchaseOrderLineItems.tagged_requisition_line``, never the stale
``Requisition.purchase_order_no`` header field (see ``reports.base.domain``).
"""

from collections import defaultdict
from types import SimpleNamespace

from django.db.models import Count, Q

from requisition_management.models import Requisition, RequisitionLineItem
from requisition_management.utils.fulfilment_sync import requisition_fulfilment_status

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, BaseRequisitionReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, table_section, truthy,
)
from ..catalogue.registry import window_days

MAX_ROWS = 5000

FULFILMENT_LABELS = {
    'NOT_STARTED': 'Not Started', 'PARTIALLY_FULFILLED': 'Partially Fulfilled',
    'FULLY_FULFILLED': 'Fully Fulfilled',
}

DETAIL_COLUMNS = [
    column('requisition_no', 'Requisition No', width=1.4, excel_width=22),
    column('date', 'Date', FMT_DATE, width=0.9),
    column('project', 'Project', width=1.5, excel_width=24),
    column('cost_center', 'Cost Center', width=1.1, excel_width=18),
    column('requester', 'Requester', width=1.2, excel_width=20),
    column('priority', 'Priority', width=0.8, align='center', excel_width=12),
    column('status', 'Status', width=0.9, align='center', excel_width=14),
    column('line_count', 'Lines', FMT_INT, width=0.6),
    column('total_amount', 'Value', FMT_MONEY, width=1.1),
    column('required_by_date', 'Required By', FMT_DATE, width=0.9),
    column('submitted_at', 'Submitted', FMT_DATE, width=0.9),
    column('approval_date', 'Approved', FMT_DATE, width=0.9),
    column('fulfilment_status', 'Fulfilment', width=1.1, align='center', excel_width=18),
    column('po_numbers', 'PO No(s)', width=1.3, excel_width=22),
]


def _po_numbers_map(requisitions):
    from procurement.purchase_order.models import PurchaseOrderLineItems

    rows = (PurchaseOrderLineItems.objects
           .filter(tagged_requisition_line__requisition__in=requisitions)
           .values('tagged_requisition_line__requisition_id', 'purchase_order__po_no')
           .distinct())
    mapping = defaultdict(list)
    for row in rows:
        mapping[row['tagged_requisition_line__requisition_id']].append(row['purchase_order__po_no'])
    return mapping


def _fulfilment_map(requisitions):
    rows = (RequisitionLineItem.objects
           .filter(requisition__in=requisitions)
           .values('requisition_id', 'issued_quantity', 'transferred_quantity', 'requisition_quantity'))
    lines_by_req = defaultdict(list)
    for row in rows:
        lines_by_req[row['requisition_id']].append(SimpleNamespace(
            issued_quantity=row['issued_quantity'], transferred_quantity=row['transferred_quantity'],
            requisition_quantity=row['requisition_quantity']))
    return {req_id: requisition_fulfilment_status(lines) for req_id, lines in lines_by_req.items()}


def _row(req, po_map, fulfilment_map):
    return {
        'requisition_no': req.requisition_no,
        'date': req.created_at.date() if req.created_at else None,
        'project': req.project.short_name or req.project.project_name,
        'cost_center': req.cost_center.cost_center_name if req.cost_center_id else '—',
        'requester': getattr(req.requested_by, 'employee_full_name', None) or '—',
        'priority': req.get_priority_display(),
        'status': req.get_requisition_status_display(),
        'line_count': req.line_count,
        'total_amount': req.total_amount,
        'required_by_date': req.required_by_date,
        'submitted_at': req.submitted_at.date() if req.submitted_at else None,
        'approval_date': req.requisition_approval_date.date() if req.requisition_approval_date else None,
        'fulfilment_status': FULFILMENT_LABELS.get(
            fulfilment_map.get(req.pk, 'NOT_STARTED'), 'Not Started'),
        'po_numbers': ', '.join(po_map.get(req.pk, [])) or '—',
    }


class HeaderSummaryReport(BaseRequisitionReport):

    REPORT_NAME = 'Requisition Summary Register'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Summary Register'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        cost_center = ctx.resolve_cost_center(params, company)
        requester = ctx.resolve_employee(params, company, key='requester')
        statuses = ctx.status_filter(params)
        basis = ctx.date_basis(params)
        date_from, date_to = ctx.date_range(params, default_days=window_days('header-summary'))

        requisitions = ctx.base_queryset(company).filter(requisition_status__in=statuses)
        if project:
            requisitions = requisitions.filter(project=project)
        if cost_center:
            requisitions = requisitions.filter(cost_center=cost_center)
        if requester:
            requisitions = requisitions.filter(requested_by=requester)
        priority = params.get('priority')
        if priority:
            requisitions = requisitions.filter(priority=priority)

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

        requisitions = requisitions.annotate(line_count=Count('line_items', distinct=True))
        requisitions = requisitions.order_by('-created_at', '-requisition_no')

        total_count = requisitions.count()
        req_list = list(requisitions[:MAX_ROWS])
        truncated = total_count > len(req_list)

        po_map = _po_numbers_map(req_list)
        fulfilment_map = _fulfilment_map(req_list)
        rows = [_row(req, po_map, fulfilment_map) for req in req_list]

        total_value = sum((req.total_amount for req in req_list), ZERO)

        by_status = {}
        for req in req_list:
            key = req.get_requisition_status_display()
            entry = by_status.setdefault(key, {'status': key, 'count': 0, 'value': ZERO})
            entry['count'] += 1
            entry['value'] += req.total_amount
        by_priority = {}
        for req in req_list:
            key = req.get_priority_display()
            entry = by_priority.setdefault(key, {'priority': key, 'count': 0, 'value': ZERO})
            entry['count'] += 1
            entry['value'] += req.total_amount

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} ({basis.replace("_", " ").title()} Date)',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'cost_center': cost_center.cost_center_name if cost_center else 'All Cost Centers',
            'requester': getattr(requester, 'employee_full_name', None) or 'All Requesters',
            'priority': dict(Requisition.PRIORITY_CHOICES).get(priority, 'All Priorities') if priority else 'All Priorities',
            'draft_requisitions': 'Included' if truthy(params.get('include_draft')) else 'Excluded',
            'search': params.get('search') or '—',
        }
        if truncated:
            info['note'] = (f'Showing the first {fmt_int(MAX_ROWS)} requisitions — narrow the filters '
                            'or use the Excel export for the full set.')

        sections = [
            cards_section([
                card('Requisitions', fmt_int(total_count), color='primary', fmt=FMT_INT),
                card('Total Value', fmt_number(total_value), color='success', excel_sum='total_amount'),
                card('Avg Lines / Requisition',
                    fmt_number((sum(r.line_count for r in req_list) / len(req_list)) if req_list else 0),
                    color='info'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Status',
                rows=list(by_status.values()),
                columns=[column('status', 'Status', width=1.4, excel_width=20),
                        column('count', 'Requisitions', FMT_INT, width=0.9),
                        column('value', 'Value', FMT_MONEY, width=1.1)],
                chart=chart('donut', 'status', 'value', title='Value by Status'),
                totals={'count': 'sum', 'value': 'sum'},
            ),
            breakdown_section(
                header='By Priority',
                rows=list(by_priority.values()),
                columns=[column('priority', 'Priority', width=1.2, excel_width=16),
                        column('count', 'Requisitions', FMT_INT, width=0.9),
                        column('value', 'Value', FMT_MONEY, width=1.1)],
                chart=chart('bar', 'priority', 'value', title='Value by Priority'),
                totals={'count': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Requisition Summary — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'line_count': 'sum', 'total_amount': 'sum'},
                empty_text='No requisitions match the selected filters.',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        if project:
            sub_title = f'{project.short_name or project.project_name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
