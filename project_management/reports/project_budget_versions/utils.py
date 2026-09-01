"""
B3 — Budget Version Comparison.

Every version of the project's budget side by side — original, each approved
revision, and the current one — with the movement between consecutive versions,
the variation orders that drove it and the contingency carried.

Movement is computed against the *previous version in sequence*, not against the
original, so a revision that reverses an earlier one shows as a reversal rather
than as a smaller cumulative change. The cumulative column against the original
is there too, since both readings matter.
"""

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_PERCENT, BaseProjectReport, ZERO,
    breakdown_section, card, cards_section, chart, column, dec, fmt_int,
    fmt_number, group_row, info_section, note_section, pct, project_scope,
    subtotal_row, table_section,
)

VERSION_COLUMNS = [
    column('budget', 'Budget', width=1.5, excel_width=24),
    column('version_no', 'Version', FMT_INT, width=0.6),
    column('version_type', 'Type', width=0.9, align='center', excel_width=14),
    column('status', 'Status', width=0.9, align='center', excel_width=14),
    column('flags', 'Flags', width=1.0, align='center', excel_width=16),
    column('approved_at', 'Approved', FMT_DATE, width=0.9, excel_width=13),
    column('contingency', 'Contingency', FMT_MONEY, width=1.1),
    column('total', 'Total Planned', FMT_MONEY, width=1.3),
    column('movement', 'Movement vs Prior', FMT_MONEY, width=1.3),
    column('cumulative', 'Cumulative vs Original', FMT_MONEY, width=1.4),
    column('movement_pct', 'Movement %', FMT_PERCENT, width=1.0),
]

VO_COLUMNS = [
    column('vo_no', 'VO No', width=0.9, excel_width=16),
    column('vo_type', 'Type', width=0.9, align='center', excel_width=14),
    column('status', 'Status', width=0.9, align='center', excel_width=14),
    column('impact', 'Value Impact', FMT_MONEY, width=1.3),
    column('revised_value', 'Revised Contract Value', FMT_MONEY, width=1.4),
    column('time_impact', 'Time Impact (days)', FMT_INT, width=1.0),
]


class ProjectBudgetVersionsReport(BaseProjectReport):

    REPORT_NAME = 'Budget Version Comparison'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Budget Versions'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.require_project(params, company)
        contract = ctx.resolve_contract(params, company, project)

        rows, summary = self._version_rows(company, project)
        vo_rows, vo_total = self._vo_rows(company, project, contract)

        original = summary['original']
        current = summary['current']
        movement = current - original

        sections = [
            cards_section([
                card('Budget Versions', fmt_int(summary['count']), color='primary',
                     fmt=FMT_INT),
                card('Original Budget', fmt_number(original), color='info'),
                card('Current Budget', fmt_number(current), color='primary'),
                card('Net Movement', fmt_number(movement),
                     color='danger' if movement > ZERO else 'success'),
                card('Movement %', fmt_number(pct(movement, original)),
                     color='info', fmt=FMT_PERCENT),
                card('Contingency Carried', fmt_number(summary['contingency']),
                     color='warning'),
                card('Variation Order Impact', fmt_number(vo_total), color='warning'),
            ]),
            info_section({
                'company': company.company_name,
                'project': f'{project.project_name} ({project.project_code})',
                'contract': contract.contract_no if contract else 'All contracts',
                'budgets': fmt_int(summary['budgets']),
                'movement_basis': 'Each version against the one before it',
            }),
            breakdown_section(
                header='Budget Total by Version',
                rows=[{'label': r['label'], 'total': r['total']}
                      for r in summary['series']],
                columns=[
                    column('label', 'Version', width=1.6, excel_width=26),
                    column('total', 'Total Planned', FMT_MONEY, width=1.4),
                ],
                chart=chart('line', 'label', 'total', title='Budget Movement'),
                empty_text='No budget version exists for this project.',
            ),
            table_section(
                header='Budget Versions',
                columns=VERSION_COLUMNS,
                rows=rows,
                totals={'movement': 'sum'},
                grouped=True,
                serial=False,
                empty_text='No budget version exists for this project.',
            ),
            table_section(
                header='Variation Orders',
                columns=VO_COLUMNS,
                rows=vo_rows,
                totals={'impact': 'sum', 'time_impact': 'sum'},
                empty_text='No approved variation order for this project.',
            ),
            note_section(
                'Movement is measured against the immediately preceding version, so a '
                'revision that undoes an earlier one reads as a reversal rather than '
                'disappearing into a cumulative figure; the cumulative column against the '
                'original is shown alongside for the other reading. Contingency is stated '
                'separately from the line total because it is a provision, not committed '
                'budget. Variation orders are listed at approved status only — a draft VO '
                'has not changed the contract.',
                header='How movement is measured',
            ),
        ]

        return {
            'company': company,
            'sub_title': f'{project.project_name} — budget revisions',
            'sections': sections,
        }

    # ── helpers ─────────────────────────────────────────────────────────────

    @staticmethod
    def _version_rows(company, project):
        from project_management.planning_and_forecasting.models import BudgetVersion

        versions = BudgetVersion.objects.filter(
            budget__company=company, budget__project=project,
        ).select_related('budget').order_by('budget__title', 'version_no')

        rows, series = [], []
        summary = {'count': 0, 'budgets': 0, 'original': ZERO, 'current': ZERO,
                   'contingency': ZERO}
        by_budget = {}
        for version in versions:
            by_budget.setdefault(version.budget_id, []).append(version)
        summary['budgets'] = len(by_budget)

        for budget_versions in by_budget.values():
            budget = budget_versions[0].budget
            rows.append(group_row(budget.title, level=0))
            original = dec(budget_versions[0].total_planned_cost)
            previous = None
            band_movement = ZERO
            for version in budget_versions:
                total = dec(version.total_planned_cost)
                contingency = dec(version.contingency_amount)
                movement = (total - previous) if previous is not None else ZERO
                band_movement += movement
                flags = ' '.join(filter(None, [
                    'baseline' if version.is_baseline else '',
                    'current' if version.is_current else '',
                ])) or '—'
                rows.append({
                    'budget': budget.title,
                    'version_no': version.version_no,
                    'version_type': version.get_version_type_display(),
                    'status': version.get_status_display(),
                    'flags': flags,
                    'approved_at': version.approved_at,
                    'contingency': contingency,
                    'total': total,
                    'movement': movement,
                    'cumulative': total - original,
                    'movement_pct': pct(movement, previous if previous else ZERO),
                })
                series.append({'label': f'{budget.title} v{version.version_no}',
                               'total': total})
                summary['count'] += 1
                if version.is_current:
                    summary['current'] += total
                    summary['contingency'] += contingency
                previous = total
            summary['original'] += original
            rows.append(subtotal_row(f'Movement — {budget.title}',
                                     {'movement': band_movement}, level=0))

        summary['series'] = series
        return rows, summary

    @staticmethod
    def _vo_rows(company, project, contract):
        vos = project_scope.variation_orders(company, project)
        if contract is not None:
            vos = vos.filter(contract=contract)
        rows, total = [], ZERO
        for vo in vos.order_by('vo_no'):
            impact = dec(vo.contract_value_impact)
            total += impact
            rows.append({
                'vo_no': vo.vo_no,
                'vo_type': vo.get_vo_type_display(),
                'status': vo.get_status_display(),
                'impact': impact,
                'revised_value': dec(vo.revised_contract_value),
                'time_impact': vo.time_impact_days or 0,
            })
        return rows, total
