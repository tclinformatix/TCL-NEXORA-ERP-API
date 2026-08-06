"""
C1 — Budget vs Requisition (BOQ Utilisation).

Every BOQ budget line against what has actually been requisitioned: planned,
committed (split by approved / submitted / received), available and %
utilised. Grouped Project ▸ Division (Project Work), the same nesting BOQ
budgeting itself uses.

Only the highest ``version_no`` per (budget header, item) is shown — the same
"latest wins" tie-break ``BudgetUtils.get_budget_line_for_item`` applies —
excluding only ``draft`` / ``deleted`` / ``rejected`` budgeting headers, which
are not yet committed budget.
"""

from decimal import Decimal

from project_management.budgeting_and_estimation.models import BOQBudgetingLine
from project_management.budgeting_and_estimation.utils.utils import BudgetUtils

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseRequisitionReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_int, fmt_number, group_row, info_section, note_section, subtotal_row,
    table_section, truthy,
)
from ..base.domain import scope_to_company

DETAIL_COLUMNS = [
    column('item', 'Item', width=1.6, excel_width=28),
    column('unit', 'Unit', width=0.5, align='center', excel_width=8),
    column('planned_qty', 'Planned Qty', FMT_NUMBER, width=1.0),
    column('planned_rate', 'Planned Rate', FMT_MONEY, width=1.0),
    column('planned_cost', 'Planned Cost', FMT_MONEY, width=1.1),
    column('submitted_qty', 'Submitted Qty', FMT_NUMBER, width=1.0),
    column('approved_qty', 'Approved Qty', FMT_NUMBER, width=1.0),
    column('received_qty', 'Received Qty', FMT_NUMBER, width=1.0),
    column('committed_qty', 'Committed Qty', FMT_NUMBER, width=1.0),
    column('available_qty', 'Available Qty', FMT_NUMBER, width=1.0),
    column('pct_utilised', '% Utilised', FMT_PERCENT, width=0.9),
]


def _latest_versions(lines):
    """Keep only the highest version_no per (budget header, item) — see module docstring."""
    best = {}
    for line in lines:
        key = (line.boq_budgeting_header_id, line.boq_item_id)
        current = best.get(key)
        if current is None or line.version_id.version_no > current.version_id.version_no:
            best[key] = line
    return list(best.values())


class BudgetUtilisationReport(BaseRequisitionReport):

    REPORT_NAME = 'Budget vs Requisition (BOQ Utilisation)'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Budget Utilisation'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        project_work = ctx.resolve_project_work(params, company, project)
        over_budget_only = truthy(params.get('over_budget_only'))

        # BOQHeader.status and BOQBudgetingHeader.status are separate approval
        # workflows that in practice do not move in lockstep — a budgeting
        # header is routinely 'submitted'/'approved' while its BOQHeader sits
        # at 'pending'/'draft'. Gate only on the budgeting header (draft and
        # deleted/rejected definitions are not yet committed budget); do not
        # additionally require the BOQHeader itself to be approved.
        lines = (scope_to_company(BOQBudgetingLine.objects.all(), company)
                .filter(boq_budgeting_header__status__in=['submitted', 'approved'])
                .select_related(
                    'unit', 'boq_item', 'version_id',
                    'boq_budgeting_header__boq_header_line__boq_header__project',
                    'boq_budgeting_header__boq_header_line__boq_header__project_work',
                ))
        if project:
            lines = lines.filter(
                boq_budgeting_header__boq_header_line__boq_header__project=project)
        if project_work:
            lines = lines.filter(
                boq_budgeting_header__boq_header_line__boq_header__project_work=project_work)

        lines = _latest_versions(lines)
        lines.sort(key=lambda l: (
            l.boq_budgeting_header.boq_header_line.boq_header.project.project_code,
            l.boq_budgeting_header.boq_header_line.boq_header.project_work.project_work_name,
            l.boq_item.name,
        ))

        rows = []
        stack = []  # [{'level':0/1,'label':..,'sums':{'planned_cost':D,'committed_qty':D}}]
        prev_keys = None
        total_planned_cost = ZERO
        total_committed_value = ZERO
        over_budget_lines = 0

        def close_to(depth):
            nonlocal stack
            while len(stack) > depth:
                grp = stack.pop()
                grand = len(stack) == 0
                prefix = 'Grand Total' if grand else 'Subtotal'
                rows.append(subtotal_row(
                    f'{prefix} — {grp["label"]}',
                    {'planned_cost': grp['sums']['planned_cost']},
                    level=grp['level'], grand=grand))
                if stack:
                    stack[-1]['sums']['planned_cost'] += grp['sums']['planned_cost']

        for line in lines:
            header = line.boq_budgeting_header.boq_header_line.boq_header
            proj = header.project
            pwork = header.project_work
            keys = (proj.project_code, pwork.project_work_id)
            if prev_keys is None:
                change_at = 0
            else:
                change_at = 2
                for i, (k, pk) in enumerate(zip(keys, prev_keys)):
                    if k != pk:
                        change_at = i
                        break
            close_to(change_at)
            labels = [proj.short_name or proj.project_name, pwork.project_work_name]
            for i in range(change_at, 2):
                rows.append(group_row(labels[i], level=i))
                stack.append({'level': i, 'label': labels[i], 'sums': {'planned_cost': ZERO}})

            breakdown = BudgetUtils.get_quantity_commitment_breakdown(pwork, line.boq_item)
            committed_qty = breakdown['total_committed_quantity']
            planned_qty = line.planned_quantity or ZERO
            available_qty = planned_qty - committed_qty
            pct_utilised = (committed_qty / planned_qty * 100) if planned_qty else Decimal('0')
            is_over = available_qty < 0
            if is_over:
                over_budget_lines += 1

            row = {
                'item': line.boq_item.name,
                'unit': getattr(line.unit, 'symbol', None) or '',
                'planned_qty': planned_qty,
                'planned_rate': line.planned_rate,
                'planned_cost': line.planned_cost,
                'submitted_qty': breakdown['submitted_quantity'],
                'approved_qty': breakdown['approved_quantity'],
                'received_qty': breakdown['received_quantity'],
                'committed_qty': committed_qty,
                'available_qty': available_qty,
                'pct_utilised': pct_utilised,
            }
            if over_budget_only and not is_over:
                prev_keys = keys
                continue

            rows.append(row)
            for grp in stack:
                grp['sums']['planned_cost'] += line.planned_cost or ZERO
            total_planned_cost += line.planned_cost or ZERO
            total_committed_value += (committed_qty * (line.planned_rate or ZERO))
            prev_keys = keys

        close_to(0)

        info = {
            'company': company.company_name,
            'project': (project.short_name or project.project_name) if project else 'All Projects',
            'division': project_work.project_work_name if project_work else 'All Divisions',
            'filter': 'Over-budget lines only' if over_budget_only else 'All lines',
        }

        sections = [
            cards_section([
                card('Planned Value', fmt_number(total_planned_cost), color='primary', excel_sum='planned_cost'),
                card('Committed Value (est.)', fmt_number(total_committed_value), color='info'),
                card('Lines Over Budget', fmt_int(over_budget_lines), color='danger', fmt=FMT_INT),
            ]),
            info_section(info),
            table_section(
                header='Budget Utilisation — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'planned_cost': 'sum'},
                empty_text='No approved BOQ budget lines match the selected filters.',
                grouped=True,
            ),
            note_section(
                'Committed Qty = Approved + Submitted + Received requisition quantity (RECIEVED still '
                'holds budget — the material has been drawn against this line, not released). '
                'Available = Planned − Committed. Only the highest budget version per item is shown, '
                'matching what a new requisition is checked against right now.',
                header='Reading this report',
            ),
        ]

        sub_title = (project.short_name or project.project_name) if project else 'All Projects'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
