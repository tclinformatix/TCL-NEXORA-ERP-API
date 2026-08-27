"""
A1 — Requisition Register.

The flagship report: every requisitioned line grouped Project ▸ Date ▸
Requisition (or an alternate grouping — see ``group_by``), reproducing the
legacy ERP's register with two corrections:

* **Only Req. Qty and Price are summed at Subtotal / Grand Total.** Estimated
  Qty, Total Req. Qty and Remaining Qty are per-BOQ-line *snapshots* — they are
  not additive across lines, so a legacy-style sum of them (the source example
  totals "Total Req. Qty" to a meaningless figure) is simply wrong. Those cells
  are left blank on totals rows instead, with a note explaining why.
* **Item type is the real field**, not the legacy REQ/GREQ numbering artefact:
  ``requisition_item_type`` is shown per line as Budgeted BOQ / General.

Every applied filter is stated in the Report Parameters block, with an
explicit "All ..." fallback when a filter was left open — a blank filter is
still visible rather than silently disappearing.
"""

from decimal import Decimal

from django.db.models import Count, Q, Sum, Value
from django.db.models.functions import Coalesce

from requisition_management.models import Requisition, RequisitionLineItem

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, BaseRequisitionReport, ZERO,
    breakdown_section, card, cards_section, chart, column, countif,
    fmt_date, fmt_int, fmt_number, group_row, info_section, note_section,
    subtotal_row, sumif, table_section, truthy,
)
from ..catalogue.registry import window_days

MAX_ROWS = 4000

ITEM_TYPE_LABELS = {'BUDGETED_BOQ_ITEMS': 'Budgeted BOQ', 'GENERAL_ITEMS': 'General'}

GROUP_LEVELS = {
    'project-date-requisition': ['project', 'date', 'requisition'],
    'project-requisition': ['project', 'requisition'],
    'requisition': ['requisition'],
    'project-project-work': ['project', 'project_work'],
}
DEFAULT_GROUP_BY = 'project-date-requisition'

ORDER_FIELDS = {
    'project': 'requisition__project__project_code',
    'date': None,  # resolved per date_basis
    'requisition': ('requisition__created_at', 'requisition__requisition_no'),
    'project_work': 'project_work__project_work_name',
}
BASIS_ORDER_FIELD = {
    'created': 'requisition__created_at',
    'submitted': 'requisition__submitted_at',
    'approved': 'requisition__requisition_approval_date',
    'required_by': 'requisition__required_by_date',
}
# Same bases, as filter lookups against the Requisition model directly
# (``__date`` transforms the two DateTimeField bases so the upper bound
# includes the whole day rather than cutting off at midnight).
BASIS_FILTER_FIELD = {
    'created': 'created_at__date',
    'submitted': 'submitted_at__date',
    'approved': 'requisition_approval_date__date',
    'required_by': 'required_by_date',
}

DETAIL_COLUMNS = [
    column('division', 'Division', width=1.3, excel_width=20),
    column('boq_item', 'BOQ Item', width=1.6, excel_width=26),
    column('product', 'Product', width=1.6, excel_width=26),
    column('remarks', 'Remarks', width=1.4, excel_width=22),
    column('type', 'Type', width=0.9, align='center', excel_width=14),
    column('unit', 'Unit', width=0.6, align='center', excel_width=10),
    column('estimated_qty', 'Estimated Qty', FMT_NUMBER, width=1.0),
    column('req_qty', 'Req. Qty', FMT_NUMBER, width=1.0),
    column('total_req_qty', 'Total Req. Qty', FMT_NUMBER, width=1.1),
    column('remaining_qty', 'Remaining Qty', FMT_NUMBER, width=1.1),
    column('unit_price', 'Unit Price', FMT_MONEY, width=1.0),
    column('price', 'Price', FMT_MONEY, width=1.1),
]


def _basis_date(req, basis):
    if basis == 'created':
        return req.created_at.date() if req.created_at else None
    if basis == 'submitted':
        return req.submitted_at.date() if req.submitted_at else None
    if basis == 'approved':
        return req.requisition_approval_date.date() if req.requisition_approval_date else None
    if basis == 'required_by':
        return req.required_by_date
    return None


def _level_key(level, line, basis):
    req = line.requisition
    if level == 'project':
        return req.project_id
    if level == 'date':
        return _basis_date(req, basis)
    if level == 'requisition':
        return req.pk
    if level == 'project_work':
        return line.project_work_id
    raise ValueError(level)


def _level_label(level, line, basis):
    req = line.requisition
    if level == 'project':
        return req.project.short_name or req.project.project_name
    if level == 'date':
        d = _basis_date(req, basis)
        return fmt_date(d) if d else 'No Date'
    if level == 'requisition':
        return req.requisition_no
    if level == 'project_work':
        return line.project_work.project_work_name if line.project_work_id else 'Unassigned / General'
    raise ValueError(level)


def _level_meta(level, line):
    if level != 'requisition':
        return {}
    req = line.requisition
    return {
        'Status': req.get_requisition_status_display(),
        'Priority': req.get_priority_display(),
        'Requester': getattr(req.requested_by, 'employee_full_name', None) or '—',
    }


def _row(line):
    boq_line = line.boq_budgeting_line
    boq_header_line = None
    if boq_line is not None:
        header = boq_line.boq_budgeting_header
        boq_header_line = getattr(header, 'boq_header_line', None) if header else None
    boq_item_label = ''
    if boq_header_line is not None:
        boq_item_label = boq_header_line.item_name or boq_header_line.description or ''
    return {
        'division': line.project_work.project_work_name if line.project_work_id else '—',
        'boq_item': boq_item_label or '—',
        'product': line.requisition_item.name,
        'remarks': line.requisition_remarks or '',
        'type': ITEM_TYPE_LABELS.get(line.requisition_item_type, line.requisition_item_type),
        'unit': getattr(line.unit, 'symbol', None) or getattr(line.unit, 'name', ''),
        'estimated_qty': boq_line.planned_quantity if boq_line else None,
        'req_qty': line.requisition_quantity or ZERO,
        'total_req_qty': line.total_committed_quantity_on_requisition_date,
        'remaining_qty': line.remaining_quantity_on_requisition_date,
        'unit_price': line.unit_price or ZERO,
        'price': line.line_total or ZERO,
    }


def _build_grouped_rows(lines, levels, basis):
    """
    Multi-level "control break" walk: group markers open/close as the level
    keys change, subtotals accumulate only Req. Qty and Price, and a level-0
    close is always labelled Grand Total — each project gets its own, per the
    legacy register's layout.
    """
    rows = []
    stack = []
    prev_keys = None

    def close_to(depth):
        while len(stack) > depth:
            grp = stack.pop()
            grand = len(stack) == 0
            prefix = 'Grand Total' if grand else 'Subtotal'
            rows.append(subtotal_row(
                f'{prefix} — {grp["label"]}',
                {'req_qty': grp['sums']['req_qty'], 'price': grp['sums']['price']},
                level=grp['level'], grand=grand,
            ))
            if stack:
                stack[-1]['sums']['req_qty'] += grp['sums']['req_qty']
                stack[-1]['sums']['price'] += grp['sums']['price']

    for line in lines:
        keys = tuple(_level_key(level, line, basis) for level in levels)
        if prev_keys is None:
            change_at = 0
        else:
            change_at = len(levels)
            for i in range(len(levels)):
                if keys[i] != prev_keys[i]:
                    change_at = i
                    break
        close_to(change_at)
        for i in range(change_at, len(levels)):
            label = _level_label(levels[i], line, basis)
            rows.append(group_row(label, level=i, meta=_level_meta(levels[i], line)))
            stack.append({'level': i, 'label': label, 'sums': {'req_qty': ZERO, 'price': ZERO}})

        row = _row(line)
        rows.append(row)
        for grp in stack:
            grp['sums']['req_qty'] += row['req_qty'] or ZERO
            grp['sums']['price'] += row['price'] or ZERO
        prev_keys = keys

    close_to(0)
    return rows


class RequisitionRegisterReport(BaseRequisitionReport):

    REPORT_NAME = 'Requisition Register'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Requisition Register'

    def _lines_queryset(self, params, company):
        ctx = self.ctx
        project = ctx.resolve_project(params, company)
        cost_center = ctx.resolve_cost_center(params, company)
        requester = ctx.resolve_employee(params, company, key='requester')
        item_category = ctx.resolve_item_category(params, company)
        item_subcategory = ctx.resolve_item_subcategory(params, company)
        item = ctx.resolve_item(params, company)
        statuses = ctx.status_filter(params)
        basis = ctx.date_basis(params)
        date_from, date_to = ctx.date_range(params, default_days=window_days('requisition-register'))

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

        basis_field = BASIS_FILTER_FIELD[basis]
        requisitions = requisitions.filter(**{f'{basis_field}__gte': date_from,
                                              f'{basis_field}__lte': date_to})

        search = (params.get('search') or '').strip()
        if search:
            requisitions = requisitions.filter(
                Q(requisition_no__icontains=search) | Q(remarks__icontains=search)
                | Q(description__icontains=search))

        lines = (RequisitionLineItem.objects
                .filter(requisition__in=requisitions)
                .select_related(
                    'requisition', 'requisition__project', 'requisition__requested_by',
                    'project_work', 'unit', 'requisition_item', 'requisition_item__sub_category__category',
                    'boq_budgeting_line', 'boq_budgeting_line__boq_budgeting_header',
                    'boq_budgeting_line__boq_budgeting_header__boq_header_line',
                ))

        item_type = params.get('item_type')
        if item_type:
            lines = lines.filter(requisition_item_type=item_type)
        if item_category:
            lines = lines.filter(requisition_item__sub_category__category=item_category)
        if item_subcategory:
            lines = lines.filter(requisition_item__sub_category=item_subcategory)
        if item:
            lines = lines.filter(requisition_item=item)

        return (lines, project, cost_center, requester, item_category, item_subcategory, item,
                statuses, basis, date_from, date_to)

    @staticmethod
    def _order_by(group_by, basis):
        levels = GROUP_LEVELS.get(group_by, GROUP_LEVELS[DEFAULT_GROUP_BY])
        fields = []
        for level in levels:
            if level == 'date':
                fields.append(BASIS_ORDER_FIELD[basis])
            else:
                field = ORDER_FIELDS[level]
                if isinstance(field, tuple):
                    fields.extend(field)
                else:
                    fields.append(field)
        fields.append('line_no')
        return levels, fields

    @staticmethod
    def _breakdowns(lines):
        by_project = (lines.values('requisition__project__project_name')
                     .annotate(value=Coalesce(Sum('line_total'), Value(ZERO)),
                               req_lines=Count('id'),
                               requisitions=Count('requisition', distinct=True))
                     .order_by('-value'))
        by_status = (lines.values('requisition__requisition_status')
                    .annotate(value=Coalesce(Sum('line_total'), Value(ZERO)), req_lines=Count('id'))
                    .order_by('-value'))
        by_category = (lines.values('requisition_item__sub_category__category__name')
                      .annotate(value=Coalesce(Sum('line_total'), Value(ZERO)), req_lines=Count('id'))
                      .order_by('-value'))
        by_type = (lines.values('requisition_item_type')
                  .annotate(value=Coalesce(Sum('line_total'), Value(ZERO)), req_lines=Count('id'))
                  .order_by('-value'))
        return list(by_project), list(by_status), list(by_category), list(by_type)

    def build(self, params):
        company = self.ctx.resolve_company(params)
        (lines, project, cost_center, requester, item_category, item_subcategory, item,
         statuses, basis, date_from, date_to) = self._lines_queryset(params, company)

        group_by = (params.get('group_by') or DEFAULT_GROUP_BY).strip()
        if group_by not in GROUP_LEVELS:
            group_by = DEFAULT_GROUP_BY
        levels, order_fields = self._order_by(group_by, basis)
        lines = lines.order_by(*order_fields)

        by_project, by_status, by_category, by_type = self._breakdowns(lines)

        totals = lines.aggregate(
            req_lines=Count('id'),
            requisitions=Count('requisition', distinct=True),
            value=Coalesce(Sum('line_total'), Value(ZERO)),
            over_budget=Count('id', filter=Q(remaining_quantity_on_requisition_date__lt=0)),
        )

        line_list = list(lines[:MAX_ROWS])
        truncated = totals['req_lines'] > len(line_list)
        rows = _build_grouped_rows(line_list, levels, basis)

        priority = params.get('priority')
        item_type = params.get('item_type')
        status_param = params.get('status')

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} ({basis.replace("_", " ").title()} Date)',
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'cost_center': cost_center.cost_center_name if cost_center else 'All Cost Centers',
            'status': dict(Requisition.REQUISITION_STATUS).get(status_param, status_param) if status_param else (
                'All (Submitted, Approved, Received, Rejected'
                + (', Draft' if truthy(params.get('include_draft')) else '') + ')'),
            'priority': dict(Requisition.PRIORITY_CHOICES).get(priority, 'All Priorities') if priority else 'All Priorities',
            'item_type': ITEM_TYPE_LABELS.get(item_type, 'All Item Types'),
            'requester': getattr(requester, 'employee_full_name', None) or 'All Requesters',
            'item_category': item_category.name if item_category else 'All Categories',
            'item_subcategory': item_subcategory.name if item_subcategory else 'All Sub-Categories',
            'item': item.name if item else 'All Items',
            'grouping': group_by.replace('-', ' -> ').title(),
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
                card('Over-Budget Lines', fmt_int(totals['over_budget']), color='danger', fmt=FMT_INT),
            ]),
            info_section(info),
            breakdown_section(
                header='Value by Project',
                rows=[{'project': r['requisition__project__project_name'] or '—',
                      'requisitions': r['requisitions'], 'lines': r['req_lines'], 'value': r['value']}
                     for r in by_project],
                columns=[
                    column('project', 'Project', width=1.8, excel_width=28),
                    column('requisitions', 'Requisitions', FMT_INT, width=0.9),
                    column('lines', 'Lines', FMT_INT, width=0.8),
                    column('value', 'Value', FMT_MONEY, width=1.1),
                ],
                chart=chart('bar', 'project', 'value', title='Value by Project'),
                share_column='value',
                totals={'requisitions': 'sum', 'lines': 'sum', 'value': 'sum'},
            ),
            breakdown_section(
                header='By Status',
                rows=[{'status': dict(Requisition.REQUISITION_STATUS).get(
                          r['requisition__requisition_status'], r['requisition__requisition_status']),
                      'lines': r['req_lines'], 'value': r['value']}
                     for r in by_status],
                columns=[
                    column('status', 'Status', width=1.4, excel_width=20),
                    column('lines', 'Lines', FMT_INT, width=0.8),
                    column('value', 'Value', FMT_MONEY, width=1.1),
                ],
                chart=chart('donut', 'status', 'value', title='Value by Status'),
                totals={'lines': 'sum', 'value': 'sum'},
            ),
            breakdown_section(
                header='By Item Category',
                rows=[{'category': r['requisition_item__sub_category__category__name'] or 'Uncategorised',
                      'lines': r['req_lines'], 'value': r['value']}
                     for r in by_category],
                columns=[
                    column('category', 'Category', width=1.6, excel_width=24),
                    column('lines', 'Lines', FMT_INT, width=0.8),
                    column('value', 'Value', FMT_MONEY, width=1.1),
                ],
                chart=chart('bar', 'category', 'value', title='Value by Item Category'),
                share_column='value',
                totals={'lines': 'sum', 'value': 'sum'},
            ),
            breakdown_section(
                header='By Item Type',
                rows=[{'type': ITEM_TYPE_LABELS.get(r['requisition_item_type'], r['requisition_item_type']),
                      'lines': r['req_lines'], 'value': r['value']}
                     for r in by_type],
                columns=[
                    column('type', 'Item Type', width=1.4, excel_width=20),
                    column('lines', 'Lines', FMT_INT, width=0.8),
                    column('value', 'Value', FMT_MONEY, width=1.1),
                ],
                chart=chart('donut', 'type', 'value', title='Value by Item Type'),
                totals={'lines': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Requisition Register — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'req_qty': 'sum', 'price': 'sum'},
                empty_text='No requisition lines match the selected filters.',
                grouped=True,
            ),
            note_section(
                'Estimated Qty, Total Req. Qty and Remaining Qty are snapshots taken against the BOQ '
                'budget line at the last status transition — they are not additive across lines, so '
                'Subtotal and Grand Total rows deliberately leave them blank and total only Req. Qty '
                'and Price. A Remaining Qty of zero or blank on a General item is expected: general '
                'items are never tracked against a BOQ budget. Total Req. Qty / Remaining Qty refresh '
                'on submit and on reject — a requisition still in Draft has not taken a snapshot yet.',
                header='Reading the register',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        if project:
            sub_title = f'{project.short_name or project.project_name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
