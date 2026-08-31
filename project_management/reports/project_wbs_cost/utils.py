"""
D1 — WBS Cost Rollup. *The hierarchy report.*

The work breakdown with money attached: budget, committed, actual, variance and
percent consumed, rolled up through **every** parent from the project down to the
individual BOQ item. Each level closes with its own subtotal.

Why the rollup is done in Python
--------------------------------
All three of this module's hierarchies are plain adjacency lists —
``WorkBreakdown.parent``, ``ProjectWorks.parent_work``, ``ScheduleTask.parent_task``
— with no ``mptt``, no materialised path and no depth column. There is no way to
ask the database for "this node and everything under it, summed"; it has to be
walked. ``base.hierarchy`` does that once, cycle-guarded, and this report
supplies the leaf metrics.

What hangs where
----------------
Budget and committed attach to the *leaf* — a BOQ budget line, which reaches a
work breakdown through its BOQ header line — and both are facts at that grain.

Actual cost is not. The general ledger has no work-breakdown dimension; its
finest project cut is the cost center. So the per-node actual column is an
**allocation** of the project's total ledger cost, spread in proportion to
budget, and the report says so on its face. The grand total is exact and ties to
the Project P&L; the per-node split is indicative. Anything else would either
leave the column empty or imply a precision the data does not have.

Orphans and cycles
------------------
A node whose parent is outside the filtered set is re-homed at the top and
flagged rather than dropped, and a cycle in the data is broken rather than
hung on. Either way every leaf's money still reaches the grand total, which is
the property that makes the subtotals trustworthy.
"""

from ..base import (
    COST_ACCOUNT_TYPES, FMT_INT, FMT_MONEY, FMT_NUMBER, FMT_PERCENT,
    BaseProjectReport, ZERO, as_grouped_rows, breakdown_section, build_tree, card,
    cards_section, chart, column, dec, fmt_int, fmt_number, fmt_percent,
    grand_totals, info_section, note_section, pct, project_scope, rollup,
    sort_tree, table_section,
)

ROLLUP_KEYS = ('budget', 'committed', 'actual', 'variance')

DETAIL_COLUMNS = [
    column('item', 'Item', width=2.2, excel_width=36),
    column('unit', 'Unit', width=0.5, align='center', excel_width=8),
    column('planned_qty', 'Planned Qty', FMT_NUMBER, width=1.0),
    column('consumed_qty', 'Consumed Qty', FMT_NUMBER, width=1.0),
    column('budget', 'Budget', FMT_MONEY, width=1.2),
    column('committed', 'Committed', FMT_MONEY, width=1.2),
    column('actual', 'Actual', FMT_MONEY, width=1.2),
    column('variance', 'Variance', FMT_MONEY, width=1.2,
           formula='={budget}-{committed}-{actual}'),
    column('consumed_pct', '% Consumed', FMT_PERCENT, width=1.0,
           formula='=IF({budget}=0,0,({committed}+{actual})/{budget}*100)'),
]


class ProjectWBSCostReport(BaseProjectReport):

    REPORT_NAME = 'WBS Cost Rollup'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'WBS Cost Rollup'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.require_project(params, company)
        work, work_ids = ctx.resolve_project_work(params, company, project)
        work_type = ctx.resolve_work_type(params, company, project)
        wbs, wbs_ids = ctx.resolve_work_breakdown(params, company, project)
        include_unposted = ctx.include_unposted(params)
        search = ctx.search(params)

        lines = project_scope.boq_budget_lines(
            company, project, project_work_ids=work_ids, wbs_ids=wbs_ids)
        if work_type is not None:
            lines = [line for line in lines
                     if (self._wbs_of(line) is not None
                         and self._wbs_of(line).work_type_id == work_type.pk)]
        if search:
            needle = search.lower()
            lines = [line for line in lines
                     if needle in (line.boq_item.name or '').lower()]

        committed = self._committed(lines)
        ledger_cost = self._ledger_cost_total(company, project, include_unposted)

        leaf_rows, leaf_values = self._leaves(lines, committed)
        tree = self._tree(company, project, lines, work_ids)
        self._allocate_actuals(leaf_values, ledger_cost)

        rollup(tree, leaf_values, ROLLUP_KEYS)
        for node in self._walk(tree):
            node.values['variance'] = (node.values['budget']
                                       - node.values['committed']
                                       - node.values['actual'])

        rows = as_grouped_rows(
            tree, ROLLUP_KEYS, leaf_rows=leaf_rows,
            meta_of=lambda node: {'consumed': fmt_percent(pct(
                node.values['committed'] + node.values['actual'],
                node.values['budget']))},
            grand_label=f'Grand Total — {project.project_name}')

        totals = grand_totals(tree, ROLLUP_KEYS)
        consumed_pct = pct(totals['committed'] + totals['actual'], totals['budget'])
        levels = self._level_summary(tree)

        sections = [
            cards_section([
                card('Budget', fmt_number(totals['budget']), color='primary',
                     excel_sum='budget'),
                card('Committed', fmt_number(totals['committed']), color='info',
                     excel_sum='committed'),
                card('Actual', fmt_number(totals['actual']), color='warning',
                     excel_sum='actual'),
                card('Variance', fmt_number(totals['variance']),
                     color='danger' if totals['variance'] < ZERO else 'success'),
                card('Consumed', fmt_percent(consumed_pct),
                     color='danger' if consumed_pct > 100 else 'success',
                     fmt=FMT_PERCENT),
                card('Hierarchy Nodes', fmt_int(sum(1 for _ in self._walk(tree))),
                     color='primary', fmt=FMT_INT),
            ]),
            info_section({
                'company': company.company_name,
                'project': f'{project.project_name} ({project.project_code})',
                'project_work': work.project_work_name if work else 'All divisions',
                'work_type': work_type.work_type if work_type else 'All work types',
                'work_breakdown': wbs.name if wbs else 'All work breakdowns',
                'subtree': ('Selected node and everything below it'
                            if (work_ids or wbs_ids) else 'Whole project'),
                'depth': fmt_int(max((node.level for node in self._walk(tree)),
                                     default=0) + 1),
                'actual_basis': ('Total ledger cost allocated pro-rata to budget — '
                                 'exact in total, indicative per node'),
                'voucher_basis': ('Posted and unposted' if include_unposted
                                  else 'Posted vouchers only'),
                'search': search or '—',
            }),
            breakdown_section(
                header='Rollup by Hierarchy Level',
                rows=levels,
                columns=[
                    column('level_label', 'Level', width=1.4, excel_width=22),
                    column('nodes', 'Nodes', FMT_INT, width=0.8),
                    column('budget', 'Budget', FMT_MONEY, width=1.2),
                    column('actual', 'Actual', FMT_MONEY, width=1.2),
                ],
                chart=chart('grouped_bar', 'level_label', None,
                            title='Budget vs Actual by Level',
                            series=[('budget', 'Budget'), ('actual', 'Actual')]),
                empty_text='No work breakdown carries budget for this project.',
            ),
            breakdown_section(
                header='Top-level Bands',
                rows=[{'node': node.label, 'budget': node.values['budget'],
                       'committed': node.values['committed'],
                       'actual': node.values['actual']} for node in tree],
                columns=[
                    column('node', 'Band', width=1.9, excel_width=30),
                    column('budget', 'Budget', FMT_MONEY, width=1.2),
                    column('committed', 'Committed', FMT_MONEY, width=1.2),
                    column('actual', 'Actual', FMT_MONEY, width=1.2),
                ],
                chart=chart('bar', 'node', 'budget', title='Budget by Band'),
                share_column='budget',
                empty_text='No work breakdown carries budget for this project.',
            ),
            table_section(
                header='WBS Cost Rollup — every level',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={key: 'sum' for key in ROLLUP_KEYS},
                grouped=True,
                empty_text='No committed budget line under the selected part of the hierarchy.',
            ),
            note_section(
                'Every level closes with its own subtotal, and each parent equals the sum '
                'of its children plus anything booked directly against it. Budget and '
                'committed are facts at the BOQ-item level. The actual column is not: the '
                'general ledger knows cost centers, not work breakdowns, so the project\'s '
                'total ledger cost is allocated across nodes in proportion to their '
                'budget. That total is exact and ties to the Project P&L — the split '
                'between nodes is indicative, and should not be read as a measured cost '
                'per work package. A node whose parent falls outside your filter is '
                're-homed at the top and flagged rather than dropped, so the bands always '
                'add up to the grand total.',
                header='How the rollup works, and what the actual column is',
            ),
        ]

        return {
            'company': company,
            'sub_title': f'{project.project_name} — cost by work breakdown',
            'sections': sections,
        }

    # ── leaves ──────────────────────────────────────────────────────────────

    @staticmethod
    def _wbs_of(line):
        header_line = line.boq_budgeting_header.boq_header_line
        return header_line.work_breakdown if header_line else None

    @staticmethod
    def _work_id_of(line):
        return line.boq_budgeting_header.boq_header_line.boq_header.project_work_id

    @classmethod
    def _node_id(cls, line):
        wbs = cls._wbs_of(line)
        return wbs.pk if wbs else cls._work_id_of(line)

    @staticmethod
    def _committed(lines):
        """Ordered value per budget line, from purchase orders tagged back through
        the requisition line."""
        from django.db.models import Sum
        from procurement.purchase_order.models import PurchaseOrderLineItems

        ids = [line.pk for line in lines]
        if not ids:
            return {}
        rows = PurchaseOrderLineItems.objects.filter(
            tagged_requisition_line__boq_budgeting_line_id__in=ids,
            purchase_order__status__in=project_scope.ORDERED_PO_STATUSES,
        ).values('tagged_requisition_line__boq_budgeting_line_id').annotate(
            value=Sum('line_total'))
        return {row['tagged_requisition_line__boq_budgeting_line_id']: dec(row['value'])
                for row in rows}

    @classmethod
    def _leaves(cls, lines, committed):
        leaf_rows, leaf_values = {}, {}
        for line in lines:
            node_id = cls._node_id(line)
            budget = dec(line.planned_cost)
            commit = committed.get(line.pk, ZERO)
            leaf_rows.setdefault(node_id, []).append({
                'item': line.boq_item.name,
                'unit': line.unit.symbol if line.unit_id else '',
                'planned_qty': dec(line.planned_quantity),
                'consumed_qty': dec(line.consumption),
                'budget': budget,
                'committed': commit,
                'actual': ZERO,
                'variance': budget - commit,
                'consumed_pct': pct(commit, budget),
            })
            values = leaf_values.setdefault(
                node_id, {key: ZERO for key in ROLLUP_KEYS})
            values['budget'] += budget
            values['committed'] += commit
        return leaf_rows, leaf_values

    @staticmethod
    def _ledger_cost_total(company, project, include_unposted):
        """Total ledger cost for the project — the same figure the Project P&L
        and Cost Ledger report, so the grand total here ties to both."""
        from ..base import gl_totals

        lines = project_scope.gl_lines(
            company, project, account_types=COST_ACCOUNT_TYPES,
            include_unposted=include_unposted)
        _, _, total = gl_totals(lines)
        return total

    @staticmethod
    def _allocate_actuals(leaf_values, ledger_cost):
        """
        Spread total ledger cost across the leaf nodes in proportion to budget.

        This is an **allocation, not a fact**, and the report says so. The
        general ledger has no work-breakdown dimension — its finest project cut
        is the cost center — so no per-node actual can be derived; some basis has
        to be chosen, and proportional-to-budget is the least misleading one
        available. The grand total is exact either way, and the last node absorbs
        the rounding so the parts always sum to it.
        """
        from decimal import Decimal

        if ledger_cost == ZERO or not leaf_values:
            return
        budget_total = sum((values['budget'] for values in leaf_values.values()), ZERO)
        if budget_total == ZERO:
            return
        cents = Decimal('0.001')
        allocated = ZERO
        nodes = list(leaf_values.values())
        for values in nodes[:-1]:
            share = (ledger_cost * values['budget'] / budget_total).quantize(cents)
            values['actual'] = share
            allocated += share
        nodes[-1]['actual'] = ledger_cost - allocated

    # ── tree ────────────────────────────────────────────────────────────────

    @classmethod
    def _tree(cls, company, project, lines, work_ids):
        from project_management.models import ProjectWorks, WorkBreakdown

        wbs_ids, work_only = set(), set()
        for line in lines:
            wbs = cls._wbs_of(line)
            if wbs:
                wbs_ids.add(wbs.pk)
            else:
                work_only.add(cls._work_id_of(line))

        tree = []
        if wbs_ids:
            nodes = WorkBreakdown.objects.filter(pk__in=wbs_ids).select_related(
                'work_type', 'parent')
            tree.extend(sort_tree(build_tree(
                nodes,
                id_of=lambda wb: wb.pk,
                parent_of=lambda wb: wb.parent_id,
                label_of=lambda wb: wb.name,
                code_of=lambda wb: wb.code or '',
            )))
        if work_only:
            works = ProjectWorks.objects.filter(pk__in=work_only).select_related(
                'parent_work')
            tree.extend(sort_tree(build_tree(
                works,
                id_of=lambda w: w.pk,
                parent_of=lambda w: w.parent_work_id if w.parent_work_id in work_only else None,
                label_of=lambda w: f'{w.project_work_name} (no work breakdown)',
                code_of=lambda w: w.project_work_id,
            )))
        return tree

    @staticmethod
    def _walk(tree):
        stack = list(tree)
        while stack:
            node = stack.pop()
            yield node
            stack.extend(node.children)

    @classmethod
    def _level_summary(cls, tree):
        levels = {}
        for node in cls._walk(tree):
            bucket = levels.setdefault(node.level, {
                'level': node.level, 'level_label': f'Level {node.level + 1}',
                'nodes': 0, 'budget': ZERO, 'actual': ZERO})
            bucket['nodes'] += 1
            # Only leaf-level nodes are summed, or every parent would re-add its
            # children's money at its own level.
            if not node.children:
                bucket['budget'] += node.values.get('budget', ZERO)
                bucket['actual'] += node.values.get('actual', ZERO)
        return [levels[key] for key in sorted(levels)]
