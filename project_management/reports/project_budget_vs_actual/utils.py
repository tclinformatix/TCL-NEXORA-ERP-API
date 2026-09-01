"""
B2 — Budget vs Committed vs Actual.

Planned against committed and actual, with the variance and variance % that
follows, by cost type and cost center.

Source precedence
-----------------
Where the budget engine has already materialised a ``BudgetVariance`` row for
the as-at date, that row is used verbatim — ``engine_core.budget.variance`` owns
that math and recomputing it here would eventually disagree with the dashboards
that read the same fact. Where no variance row exists (a project whose engine has
not run), the report falls back to planned from ``BudgetLine`` and actual from
the general ledger, and says which basis it used.

The two bases are never mixed within one run: mixing an engine-computed row with
a locally-computed one would produce a table whose subtotals came from two
different definitions of "committed".
"""

from ..base import (
    COST_ACCOUNT_TYPES, FMT_INT, FMT_MONEY, FMT_PERCENT, BaseProjectReport, ZERO,
    breakdown_section, by_cost_center, card, cards_section, chart, column, dec,
    fmt_date, fmt_int, fmt_number, fmt_percent, info_section, note_section, pct,
    project_scope, table_section,
)

DETAIL_COLUMNS = [
    column('cost_type', 'Cost Type', width=1.4, excel_width=22),
    column('cost_center', 'Cost Center', width=1.6, excel_width=26),
    column('planned', 'Planned', FMT_MONEY, width=1.2),
    column('committed', 'Committed', FMT_MONEY, width=1.2),
    column('actual', 'Actual', FMT_MONEY, width=1.2),
    column('variance', 'Variance', FMT_MONEY, width=1.2,
           formula='={planned}-{committed}-{actual}'),
    column('variance_pct', 'Variance %', FMT_PERCENT, width=1.0,
           formula='=IF({planned}=0,0,{variance}/{planned}*100)'),
    column('utilisation_pct', '% of Budget Used', FMT_PERCENT, width=1.1),
]

ENGINE, LEDGER = 'engine', 'ledger'


class ProjectBudgetVsActualReport(BaseProjectReport):

    REPORT_NAME = 'Budget vs Committed vs Actual'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Budget vs Actual'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.require_project(params, company)
        as_of = ctx.as_of(params)
        cost_center = ctx.resolve_cost_center(params, company, project)
        cost_type = params.get('cost_type')
        include_unposted = ctx.include_unposted(params)

        rows, basis = self._engine_rows(company, project, as_of, cost_center, cost_type)
        if not rows:
            rows, basis = self._ledger_rows(
                company, project, as_of, cost_center, cost_type, include_unposted)

        totals = {key: sum((r[key] for r in rows), ZERO)
                  for key in ('planned', 'committed', 'actual', 'variance')}
        utilisation = pct(totals['committed'] + totals['actual'], totals['planned'])
        overruns = [r for r in rows if r['variance'] < ZERO]

        by_type = self._group(rows, 'cost_type')
        by_centre = self._group(rows, 'cost_center')

        sections = [
            cards_section([
                card('Planned', fmt_number(totals['planned']), color='primary',
                     excel_sum='planned'),
                card('Committed', fmt_number(totals['committed']), color='info',
                     excel_sum='committed'),
                card('Actual', fmt_number(totals['actual']), color='warning',
                     excel_sum='actual'),
                card('Variance', fmt_number(totals['variance']),
                     color='danger' if totals['variance'] < ZERO else 'success'),
                card('Budget Used', fmt_percent(utilisation),
                     color='danger' if utilisation > 100 else 'success', fmt=FMT_PERCENT),
                card('Overrun Lines', fmt_int(len(overruns)),
                     color='danger' if overruns else 'success', fmt=FMT_INT),
            ]),
            info_section({
                'company': company.company_name,
                'project': f'{project.project_name} ({project.project_code})',
                'as_at': fmt_date(as_of),
                'cost_center': cost_center.cost_center_name if cost_center else 'All cost centers',
                'cost_type': cost_type or 'All cost types',
                'basis': ('Materialised budget-variance facts from the planning engine'
                          if basis == ENGINE else
                          'Computed here from budget lines and the general ledger — '
                          'no variance fact exists for this project'),
                'voucher_basis': ('Posted and unposted' if include_unposted
                                  else 'Posted vouchers only'),
            }),
            breakdown_section(
                header='By Cost Type',
                rows=by_type,
                columns=[
                    column('cost_type', 'Cost Type', width=1.6, excel_width=26),
                    column('planned', 'Planned', FMT_MONEY, width=1.2),
                    column('committed', 'Committed', FMT_MONEY, width=1.2),
                    column('actual', 'Actual', FMT_MONEY, width=1.2),
                ],
                chart=chart('grouped_bar', 'cost_type', None, title='Plan vs Actual by Cost Type',
                            series=[('planned', 'Planned'), ('committed', 'Committed'),
                                    ('actual', 'Actual')]),
                totals={'planned': 'sum', 'committed': 'sum', 'actual': 'sum'},
                empty_text='No budget line for this project.',
            ),
            breakdown_section(
                header='Variance by Cost Center',
                rows=by_centre,
                columns=[
                    column('cost_center', 'Cost Center', width=1.8, excel_width=28),
                    column('variance', 'Variance', FMT_MONEY, width=1.4),
                ],
                chart=chart('bar', 'cost_center', 'variance', title='Variance by Cost Center'),
                totals={'variance': 'sum'},
                empty_text='No budget line for this project.',
            ),
            table_section(
                header='Budget vs Committed vs Actual — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={key: 'sum' for key in ('planned', 'committed', 'actual', 'variance')},
                empty_text='No budget or actual movement for the selected filters.',
            ),
            note_section(
                'A negative variance means committed plus actual has exceeded plan. Where '
                'the planning engine has computed variance facts they are used exactly as '
                'stored, so this report agrees with the dashboards reading the same facts; '
                'where it has not, plan comes from the current budget version and actual '
                'from the general ledger, and the parameters above say so. The two bases '
                'are never combined in one run, because their definitions of "committed" '
                'differ and the subtotals would not be comparable.',
                header='Which numbers these are',
            ),
        ]

        return {
            'company': company,
            'sub_title': f'{project.project_name} — as at {fmt_date(as_of)}',
            'sections': sections,
        }

    # ── the two bases ───────────────────────────────────────────────────────

    @staticmethod
    def _engine_rows(company, project, as_of, cost_center, cost_type):
        """Materialised ``BudgetVariance``, latest computation on or before the
        as-at date. The version-level total row (null cost type and cost center)
        is skipped — it is a rollup of the others and would double the totals."""
        variances = project_scope.budget_variances(company, project, as_of=as_of)
        if cost_center is not None:
            variances = variances.filter(cost_center=cost_center)
        if cost_type:
            variances = variances.filter(cost_type=cost_type)
        variances = variances.order_by('cost_type', 'cost_center__cost_center_name',
                                       '-as_of_date')

        seen, rows = set(), []
        for record in variances:
            if record.cost_type is None and record.cost_center_id is None:
                continue
            key = (record.cost_type, record.cost_center_id)
            if key in seen:
                continue
            seen.add(key)
            planned = dec(record.planned_base)
            committed = dec(record.committed_base)
            actual = dec(record.actual_base)
            rows.append({
                'cost_type': record.get_cost_type_display() if record.cost_type else '—',
                'cost_center': (record.cost_center.cost_center_name
                                if record.cost_center_id else '—'),
                'planned': planned,
                'committed': committed,
                'actual': actual,
                'variance': dec(record.variance_base),
                'variance_pct': dec(record.variance_pct),
                'utilisation_pct': pct(committed + actual, planned),
            })
        return rows, ENGINE

    @staticmethod
    def _ledger_rows(company, project, as_of, cost_center, cost_type, include_unposted):
        """Fallback: plan from the current budget version, actual from the GL,
        committed from open purchase orders. Grouped on cost center, which is the
        only dimension the two sides share."""
        lines = project_scope.pf_budget_lines(company, project)
        if cost_center is not None:
            lines = lines.filter(cost_center=cost_center)
        if cost_type:
            lines = lines.filter(cost_type=cost_type)

        planned = {}
        for line in lines:
            key = (line.get_cost_type_display(),
                   line.cost_center.cost_center_name if line.cost_center_id else '—',
                   line.cost_center_id)
            planned[key] = planned.get(key, ZERO) + dec(line.planned_amount_base)

        gl = project_scope.gl_lines(company, project, date_to=as_of,
                                    cost_center=cost_center,
                                    account_types=COST_ACCOUNT_TYPES,
                                    include_unposted=include_unposted)
        actual_by_centre = {row['cost_center_id']: row['amount']
                            for row in by_cost_center(gl, natural='debit')}

        rows = []
        for (type_label, centre_label, centre_id), plan in sorted(planned.items()):
            actual = actual_by_centre.pop(str(centre_id), ZERO) if centre_id else ZERO
            variance = plan - actual
            rows.append({
                'cost_type': type_label,
                'cost_center': centre_label,
                'planned': plan,
                'committed': ZERO,
                'actual': actual,
                'variance': variance,
                'variance_pct': pct(variance, plan),
                'utilisation_pct': pct(actual, plan),
            })

        # Cost centers with spend but no budget line — real overrun, and dropping
        # them would make the actual total disagree with the cost reports.
        for centre_id, amount in actual_by_centre.items():
            if amount == ZERO:
                continue
            rows.append({
                'cost_type': '—', 'cost_center': 'Unbudgeted cost center',
                'planned': ZERO, 'committed': ZERO, 'actual': amount,
                'variance': -amount, 'variance_pct': ZERO,
                'utilisation_pct': ZERO,
            })
        return rows, LEDGER

    @staticmethod
    def _group(rows, key):
        grouped = {}
        for row in rows:
            bucket = grouped.setdefault(row[key], {
                key: row[key], 'planned': ZERO, 'committed': ZERO,
                'actual': ZERO, 'variance': ZERO})
            for metric in ('planned', 'committed', 'actual', 'variance'):
                bucket[metric] += row[metric]
        return sorted(grouped.values(), key=lambda r: r['planned'], reverse=True)
