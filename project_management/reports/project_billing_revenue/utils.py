"""
A5 — Contract Billing & Revenue Recognition.

Three layers of the same story, stacked so they can be reconciled against each
other:

1. **Contract value** — the original, plus approved variation orders, giving the
   revised value everything else is measured against.
2. **Billing** — the IPC ladder. Each certificate's gross work value, escalation,
   retention withheld, advance recovered, tax and VAT, down to net certified;
   with the cumulative-to-date the next certificate will open from.
3. **Revenue** — the percentage-of-completion run: how much of that contract
   value has been *earned* as opposed to billed, and the unbilled / deferred gap
   between the two.

Billing and revenue diverge on purpose — that gap is the whole point of POC
accounting, and a report that hid it would be useless. The final band puts them
side by side.
"""

from ..base import (
    FMT_MONEY, FMT_PERCENT, BaseProjectReport, ZERO, breakdown_section, card,
    cards_section, chart, column, dec, fmt_date, fmt_int, fmt_number, fmt_percent,
    info_section, note_section, pct, project_scope, running_total, table_section,
)
from ..catalogue.registry import window_days

IPC_COLUMNS = [
    column('ipc_no', 'IPC No', width=0.9, excel_width=16),
    column('period', 'Period', width=1.5, excel_width=24),
    column('status', 'Status', width=0.8, align='center', excel_width=13),
    column('gross', 'Gross Work Value', FMT_MONEY, width=1.2),
    column('escalation', 'Escalation', FMT_MONEY, width=1.0),
    column('retention', 'Retention', FMT_MONEY, width=1.0),
    column('advance_recovery', 'Advance Recovery', FMT_MONEY, width=1.1),
    column('tax', 'Tax', FMT_MONEY, width=0.9),
    column('vat', 'VAT', FMT_MONEY, width=0.9),
    column('net', 'Net Certified', FMT_MONEY, width=1.2),
    column('cumulative', 'Cumulative', FMT_MONEY, width=1.2),
]


class ProjectBillingRevenueReport(BaseProjectReport):

    REPORT_NAME = 'Contract Billing & Revenue Recognition'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Billing & Revenue'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.require_project(params, company)
        date_from, date_to = ctx.date_range(
            params, default_days=window_days('project-billing-revenue'))
        contract = ctx.resolve_contract(params, company, project)
        status = params.get('status')

        contracts = project_scope.contracts(company, project)
        if contract is not None:
            contracts = contracts.filter(pk=contract.pk)
        contract_value = sum((dec(c.contract_value) for c in contracts), ZERO)
        original_value = sum((dec(c.original_value) for c in contracts), ZERO)

        vos = project_scope.variation_orders(company, project)
        vo_impact = sum((dec(v.contract_value_impact) for v in vos), ZERO)
        revised_value = contract_value + vo_impact

        ipcs = project_scope.ipcs(company, project, date_from, date_to,
                                  statuses=[status] if status else None)
        if contract is not None:
            ipcs = ipcs.filter(contract=contract)
        ipcs = ipcs.order_by('contract__contract_no', 'period_to', 'ipc_no')

        rows, totals = self._ipc_rows(ipcs)
        run = project_scope.revenue_runs(company, project, as_of=date_to).first()

        recognised = dec(run.recognised_revenue_to_date) if run else ZERO
        recognised_cost = dec(run.recognised_cost_to_date) if run else ZERO
        billed = dec(run.billed_to_date) if run else totals['net']
        unbilled = dec(run.unbilled_amount) if run else ZERO
        deferred = dec(run.deferred_amount) if run else ZERO
        percent_complete = dec(run.percent_complete) if run else ZERO

        reconciliation = [
            {'measure': 'Revenue recognised to date', 'amount': recognised},
            {'measure': 'Cost recognised to date', 'amount': recognised_cost},
            {'measure': 'Margin recognised to date', 'amount': recognised - recognised_cost},
            {'measure': 'Billed to date', 'amount': billed},
            {'measure': 'Unbilled (earned, not yet certified)', 'amount': unbilled},
            {'measure': 'Deferred (certified, not yet earned)', 'amount': deferred},
        ]

        sections = [
            cards_section([
                card('Original Contract Value', fmt_number(original_value or contract_value),
                     color='primary'),
                card('Variation Orders', fmt_number(vo_impact), color='warning'),
                card('Revised Contract Value', fmt_number(revised_value), color='primary'),
                card('Net Certified to Date', fmt_number(totals['net']),
                     color='info', excel_sum='net'),
                card('Retention Withheld', fmt_number(totals['retention']),
                     color='warning', excel_sum='retention'),
                card('Revenue Recognised', fmt_number(recognised), color='success'),
                card('Percent Complete', fmt_percent(percent_complete),
                     color='success', fmt=FMT_PERCENT),
                card('Billed vs Revised', fmt_percent(pct(totals['net'], revised_value)),
                     color='info', fmt=FMT_PERCENT),
            ]),
            info_section({
                'company': company.company_name,
                'project': f'{project.project_name} ({project.project_code})',
                'contract': contract.contract_no if contract else 'All contracts',
                'client': contract.client_name if contract else '—',
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'status': status or 'Certified and beyond',
                'revenue_run': (f'{run.run_no} ({run.method}) as at {fmt_date(run.as_of_date)}'
                                if run else 'No posted revenue-recognition run'),
                'certificates': fmt_int(len(rows)),
            }),
            breakdown_section(
                header='Contract Value Movement',
                rows=[
                    {'measure': 'Original value', 'amount': original_value or contract_value},
                    {'measure': 'Variation orders (approved)', 'amount': vo_impact},
                    {'measure': 'Revised value', 'amount': revised_value},
                    {'measure': 'Certified to date', 'amount': totals['net']},
                ],
                columns=[
                    column('measure', 'Measure', width=2.0, excel_width=32),
                    column('amount', 'Amount', FMT_MONEY, width=1.4),
                ],
                chart=chart('bar', 'measure', 'amount', title='Contract Value'),
            ),
            breakdown_section(
                header='Billed against Earned',
                rows=reconciliation,
                columns=[
                    column('measure', 'Measure', width=2.4, excel_width=38),
                    column('amount', 'Amount', FMT_MONEY, width=1.4),
                ],
                chart=chart('bar', 'measure', 'amount', title='Revenue vs Billing'),
                empty_text='No revenue-recognition run posted for this project.',
            ),
            breakdown_section(
                header='Certification over Time',
                rows=[{'period': r['period'], 'net': r['net'], 'cumulative': r['cumulative']}
                      for r in rows],
                columns=[
                    column('period', 'Period', width=1.6, excel_width=26),
                    column('net', 'Net Certified', FMT_MONEY, width=1.2),
                    column('cumulative', 'Cumulative', FMT_MONEY, width=1.2),
                ],
                chart=chart('line', 'period', 'cumulative', title='Cumulative Certified'),
                empty_text='No certificate issued in this period.',
            ),
            table_section(
                header='Interim Payment Certificates',
                columns=IPC_COLUMNS,
                rows=rows,
                totals={key: 'sum' for key in
                        ('gross', 'escalation', 'retention', 'advance_recovery',
                         'tax', 'vat', 'net')},
                serial=False,
                empty_text='No interim payment certificate for the selected filters.',
            ),
            note_section(
                'Net certified is what the client owes for the period; revenue recognised '
                'is what the project has earned on a percentage-of-completion basis. The '
                'two are not meant to agree — the difference is exactly the unbilled and '
                'deferred amounts shown above. Retention is withheld from the certificate '
                'and released later; it is a receivable, not a loss, and is tracked in the '
                'Retention & Advance Register. Certificates still in draft or rejected are '
                'excluded unless a status filter asks for them.',
                header='Billing against earning',
            ),
        ]

        return {
            'company': company,
            'sub_title': f'{project.project_name} — {fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }

    @staticmethod
    def _ipc_rows(ipcs):
        """One row per certificate, cumulative running per contract — a running
        total across contracts would be meaningless, since each has its own
        ladder."""
        rows = []
        totals = {key: ZERO for key in
                  ('gross', 'escalation', 'retention', 'advance_recovery', 'tax', 'vat', 'net')}
        by_contract = {}
        for ipc in ipcs:
            by_contract.setdefault(ipc.contract_id, []).append(ipc)

        for certificates in by_contract.values():
            contract_rows = []
            for ipc in certificates:
                row = {
                    'ipc_no': ipc.ipc_no,
                    'period': f'{fmt_date(ipc.period_from)} – {fmt_date(ipc.period_to)}',
                    'status': ipc.get_status_display(),
                    'gross': dec(ipc.gross_work_value),
                    'escalation': dec(ipc.escalation_amount),
                    'retention': dec(ipc.retention_amount),
                    'advance_recovery': dec(ipc.advance_recovery_amount),
                    'tax': dec(ipc.tax_amount),
                    'vat': dec(ipc.vat_amount),
                    'net': dec(ipc.net_certified_amount),
                }
                for key in totals:
                    totals[key] += row[key]
                contract_rows.append(row)
            running_total(contract_rows, 'net', 'cumulative')
            rows.extend(contract_rows)
        return rows, totals
