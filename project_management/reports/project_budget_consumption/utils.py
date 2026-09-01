"""
B1 — Budget Consumption (BOQ Utilisation).

The BOQ budget against everything that has been drawn on it: requisitioned,
ordered, received and consumed — with what remains available and the percentage
utilised, banded down the full work hierarchy
(Project ▸ Project Work ▸ Work Breakdown ▸ BOQ Item).

Version handling
----------------
Only the highest ``version_no`` per (budget header, item) is shown — the same
"latest wins" tie-break ``BudgetUtils.get_budget_line_for_item`` applies. Without
it every revised line appears twice and the budget total is nonsense. Draft,
rejected and deleted budgeting headers are excluded: they are not committed
budget.

Why the four fulfilment columns are all quantities
--------------------------------------------------
A BOQ line's rate is fixed at budget time; comparing a requisitioned *value* to a
planned value would fold rate variance into what is meant to be a quantity
control. Quantity is the honest comparison, and value follows from it at the
planned rate.
"""


from django.db.models import Sum

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseProjectReport, ZERO,
    as_grouped_rows, breakdown_section, build_tree, card, cards_section, chart,
    column, dec, fmt_int, fmt_number, fmt_percent, info_section, note_section,
    pct, project_scope, rollup, sort_tree, table_section, top_n,
)

ROLLUP_KEYS = ('planned_cost', 'requisition_value', 'purchase_value',
               'consumed_value', 'available_value')

DETAIL_COLUMNS = [
    column('item', 'Item', width=2.0, excel_width=32),
    column('unit', 'Unit', width=0.5, align='center', excel_width=8),
    column('planned_qty', 'Planned Qty', FMT_NUMBER, width=1.0),
    column('planned_rate', 'Planned Rate', FMT_MONEY, width=1.0),
    column('planned_cost', 'Planned Cost', FMT_MONEY, width=1.1),
    column('requisition_qty', 'Requisitioned', FMT_NUMBER, width=1.0),
    column('purchase_qty', 'Ordered', FMT_NUMBER, width=1.0),
    column('received_qty', 'Received', FMT_NUMBER, width=1.0),
    column('consumed_qty', 'Consumed', FMT_NUMBER, width=1.0),
    column('available_qty', 'Available', FMT_NUMBER, width=1.0,
           formula='={planned_qty}-{consumed_qty}'),
    column('consumed_value', 'Consumed Value', FMT_MONEY, width=1.2),
    column('available_value', 'Available Value', FMT_MONEY, width=1.2),
    column('pct_utilised', '% Utilised', FMT_PERCENT, width=0.9,
           formula='=IF({planned_qty}=0,0,{consumed_qty}/{planned_qty}*100)'),
]


class ProjectBudgetConsumptionReport(BaseProjectReport):

    REPORT_NAME = 'Budget Consumption (BOQ Utilisation)'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Budget Consumption'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.require_project(params, company)
        work, work_ids = ctx.resolve_project_work(params, company, project)
        work_type = ctx.resolve_work_type(params, company, project)
        wbs, wbs_ids = ctx.resolve_work_breakdown(params, company, project)
        item = ctx.resolve_item(params, company)
        item_category = ctx.resolve_item_category(params, company)
        over_budget_only = ctx.flag(params, 'over_budget_only')
        search = ctx.search(params)

        lines = project_scope.boq_budget_lines(
            company, project, project_work_ids=work_ids, wbs_ids=wbs_ids)
        if work_type is not None:
            lines = [line for line in lines
                     if self._work_breakdown(line) is not None
                     and self._work_breakdown(line).work_type_id == work_type.pk]
        if item is not None:
            lines = [line for line in lines if line.boq_item_id == item.pk]
        if item_category is not None:
            lines = [line for line in lines
                     if line.boq_item.sub_category_id
                     and line.boq_item.sub_category.category_id == item_category.pk]
        if search:
            needle = search.lower()
            lines = [line for line in lines if needle in (line.boq_item.name or '').lower()]

        fulfilment = self._fulfilment(lines)
        leaf_rows, leaf_values, totals = self._rows(lines, fulfilment, over_budget_only)

        tree = self._tree(company, project, lines)
        rollup(tree, leaf_values, ROLLUP_KEYS)
        rows = as_grouped_rows(tree, ROLLUP_KEYS, leaf_rows=leaf_rows,
                               grand_label='Grand Total — Project')

        utilisation = pct(totals['consumed_value'], totals['planned_cost'])
        over = [row for row in leaf_rows_flat(leaf_rows)
                if row['consumed_qty'] > row['planned_qty']]

        sections = [
            cards_section([
                card('Budget Lines', fmt_int(len(lines)), color='primary', fmt=FMT_INT),
                card('Planned Cost', fmt_number(totals['planned_cost']), color='info'),
                card('Consumed Value', fmt_number(totals['consumed_value']), color='warning'),
                card('Available', fmt_number(totals['available_value']),
                     color='success' if totals['available_value'] >= ZERO else 'danger'),
                card('Utilised', fmt_percent(utilisation),
                     color='danger' if utilisation > 100 else 'success', fmt=FMT_PERCENT),
                card('Lines Over Budget', fmt_int(len(over)),
                     color='danger' if over else 'success', fmt=FMT_INT),
            ]),
            info_section({
                'company': company.company_name,
                'project': f'{project.project_name} ({project.project_code})',
                'project_work': work.project_work_name if work else 'All divisions',
                'work_type': work_type.work_type if work_type else 'All work types',
                'work_breakdown': wbs.name if wbs else 'All work breakdowns',
                'item_category': item_category.name if item_category else 'All categories',
                'subtree': ('Selected node and everything below it'
                            if (work_ids or wbs_ids) else 'Whole project'),
                'budget_version': 'Latest approved version per item',
                'filter': 'Over-budget lines only' if over_budget_only else 'All lines',
                'search': search or '—',
            }),
            breakdown_section(
                header='Most Consumed Items',
                rows=top_n([{'item': r['item'], 'consumed_value': r['consumed_value']}
                            for r in leaf_rows_flat(leaf_rows)], 'consumed_value', limit=12),
                columns=[
                    column('item', 'Item', width=2.0, excel_width=32),
                    column('consumed_value', 'Consumed Value', FMT_MONEY, width=1.4),
                ],
                chart=chart('pareto', 'item', 'consumed_value', title='Consumption Concentration'),
                empty_text='Nothing consumed against this budget yet.',
            ),
            breakdown_section(
                header='Planned against Consumed',
                rows=[{'measure': 'Planned', 'amount': totals['planned_cost']},
                      {'measure': 'Requisitioned', 'amount': totals['requisition_value']},
                      {'measure': 'Ordered', 'amount': totals['purchase_value']},
                      {'measure': 'Consumed', 'amount': totals['consumed_value']}],
                columns=[
                    column('measure', 'Stage', width=1.6, excel_width=26),
                    column('amount', 'Value', FMT_MONEY, width=1.4),
                ],
                chart=chart('bar', 'measure', 'amount', title='Budget Drawdown'),
            ),
            table_section(
                header='Budget Consumption — Project ▸ Work ▸ Work Breakdown ▸ Item',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={key: 'sum' for key in
                        ('planned_cost', 'consumed_value', 'available_value')},
                grouped=True,
                empty_text='No committed BOQ budget line for the selected filters.',
            ),
            note_section(
                'Only the latest version of each budget line is shown; draft, rejected and '
                'deleted budgeting headers are excluded because they are not committed '
                'budget. Fulfilment is compared in quantity rather than value — a BOQ '
                'line\'s rate is fixed when the budget is set, so comparing values would '
                'fold rate variance into what is meant to be a quantity control. Every '
                'level of the work hierarchy closes with its own subtotal, and a node '
                'whose parent falls outside your filter is re-homed at the top rather than '
                'dropped, so the bands always add up to the grand total.',
                header='Version, basis and hierarchy',
            ),
        ]

        return {
            'company': company,
            'sub_title': f'{project.project_name} — budget utilisation',
            'sections': sections,
        }

    # ── data assembly ───────────────────────────────────────────────────────

    @staticmethod
    def _work_breakdown(line):
        header_line = line.boq_budgeting_header.boq_header_line
        return header_line.work_breakdown if header_line else None

    @staticmethod
    def _fulfilment(lines):
        """Requisitioned / ordered / received / consumed per budget line, in three
        grouped queries rather than three per line."""
        from procurement.purchase_order.models import PurchaseOrderLineItems
        from requisition_management.models import RequisitionLineItem

        ids = [line.pk for line in lines]
        if not ids:
            return {}

        result = {pk: {'requisition_qty': ZERO, 'requisition_value': ZERO,
                       'purchase_qty': ZERO, 'purchase_value': ZERO,
                       'received_qty': ZERO, 'consumed_qty': ZERO} for pk in ids}

        requisitions = RequisitionLineItem.objects.filter(
            boq_budgeting_line_id__in=ids,
        ).values('boq_budgeting_line_id').annotate(
            qty=Sum('requisition_quantity'), value=Sum('line_total'),
            received=Sum('received_quantity'))
        for row in requisitions:
            entry = result[row['boq_budgeting_line_id']]
            entry['requisition_qty'] = dec(row['qty'])
            entry['requisition_value'] = dec(row['value'])
            entry['received_qty'] = dec(row['received'])

        purchases = PurchaseOrderLineItems.objects.filter(
            tagged_requisition_line__boq_budgeting_line_id__in=ids,
            purchase_order__status__in=project_scope.ORDERED_PO_STATUSES,
        ).values('tagged_requisition_line__boq_budgeting_line_id').annotate(
            qty=Sum('ordered_quantity'), value=Sum('line_total'))
        for row in purchases:
            entry = result[row['tagged_requisition_line__boq_budgeting_line_id']]
            entry['purchase_qty'] = dec(row['qty'])
            entry['purchase_value'] = dec(row['value'])

        return result

    @classmethod
    def _rows(cls, lines, fulfilment, over_budget_only):
        """Leaf rows keyed by the tree node they hang under, plus the metric dict
        the rollup sums."""
        leaf_rows, leaf_values = {}, {}
        totals = {key: ZERO for key in ROLLUP_KEYS}

        for line in lines:
            wbs = cls._work_breakdown(line)
            node_id = wbs.pk if wbs else cls._work_id(line)
            metrics = fulfilment.get(line.pk, {})
            planned_qty = dec(line.planned_quantity)
            planned_rate = dec(line.planned_rate)
            planned_cost = dec(line.planned_cost)
            consumed_qty = dec(line.consumption)
            consumed_value = consumed_qty * planned_rate
            available_qty = planned_qty - consumed_qty

            if over_budget_only and consumed_qty <= planned_qty:
                continue

            row = {
                'item': line.boq_item.name,
                'unit': line.unit.symbol if line.unit_id else '',
                'planned_qty': planned_qty,
                'planned_rate': planned_rate,
                'planned_cost': planned_cost,
                'requisition_qty': metrics.get('requisition_qty', ZERO),
                'purchase_qty': metrics.get('purchase_qty', ZERO),
                'received_qty': metrics.get('received_qty', ZERO),
                'consumed_qty': consumed_qty,
                'available_qty': available_qty,
                'consumed_value': consumed_value,
                'available_value': planned_cost - consumed_value,
                'pct_utilised': pct(consumed_qty, planned_qty),
            }
            leaf_rows.setdefault(node_id, []).append(row)

            values = leaf_values.setdefault(node_id, {key: ZERO for key in ROLLUP_KEYS})
            values['planned_cost'] += planned_cost
            values['requisition_value'] += metrics.get('requisition_value', ZERO)
            values['purchase_value'] += metrics.get('purchase_value', ZERO)
            values['consumed_value'] += consumed_value
            values['available_value'] += planned_cost - consumed_value

        # Totals come from the same per-node values the tree rolls up, so the
        # cards and the grand-total row can never drift apart.
        totals = {key: sum((values[key] for values in leaf_values.values()), ZERO)
                  for key in ROLLUP_KEYS}
        return leaf_rows, leaf_values, totals

    @staticmethod
    def _work_id(line):
        header = line.boq_budgeting_header.boq_header_line.boq_header
        return header.project_work_id

    @classmethod
    def _tree(cls, company, project, lines):
        """Work Breakdown tree for the nodes the filtered lines actually touch,
        plus a synthetic node per project work for lines with no work breakdown —
        ``BOQHeaderLineItem.work_breakdown`` is nullable, and those lines would
        otherwise have nowhere to hang."""
        from project_management.models import ProjectWorks, WorkBreakdown

        wbs_ids, work_ids = set(), set()
        for line in lines:
            wbs = cls._work_breakdown(line)
            if wbs:
                wbs_ids.add(wbs.pk)
            else:
                work_ids.add(cls._work_id(line))

        nodes = []
        if wbs_ids:
            nodes.extend(WorkBreakdown.objects.filter(pk__in=wbs_ids).select_related(
                'work_type', 'parent'))
        tree = sort_tree(build_tree(
            nodes,
            id_of=lambda wb: wb.pk,
            parent_of=lambda wb: wb.parent_id,
            label_of=lambda wb: wb.name,
            code_of=lambda wb: wb.code or '',
        ))
        if work_ids:
            works = ProjectWorks.objects.filter(pk__in=work_ids)
            tree.extend(sort_tree(build_tree(
                works,
                id_of=lambda w: w.pk,
                parent_of=lambda w: None,
                label_of=lambda w: f'{w.project_work_name} (no work breakdown)',
                code_of=lambda w: w.project_work_id,
            )))
        return tree


def leaf_rows_flat(leaf_rows):
    return [row for rows in leaf_rows.values() for row in rows]
