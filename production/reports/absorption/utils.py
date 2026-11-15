"""
Absorption vs Actual — labour, machine and overhead the work-center rates charged to WIP against the plants'
actual spend, per plant cost center. The live figures an overhead true-up would post (M-10 rules: vouchers
awaiting posting count, and are shown separately as pending).
"""
from django.core.exceptions import ValidationError

from ..base import (
    FMT_DATE, FMT_MONEY, BaseProductionReport, ZERO,
    breakdown_section, card, cards_section, chart, column, fmt_date, fmt_number, info_section,
    note_section, table_section,
)

COLUMNS = [
    column('cost_center', 'Plant Cost Center', width=1.6, excel_width=30),
    column('kind', 'Kind', width=0.7),
    column('actual_amount', 'Actual Spend', FMT_MONEY, width=1.0),
    column('absorbed_amount', 'Absorbed', FMT_MONEY, width=1.0),
    column('variance', 'Under / (Over)', FMT_MONEY, width=1.0),
    column('position', 'Position', width=0.9),
    column('pending_amount', 'Awaiting Posting', FMT_MONEY, width=1.0),
]

RUN_COLUMNS = [
    column('run_no', 'True-up', width=1.1, excel_width=20),
    column('date_from', 'From', FMT_DATE, width=0.8),
    column('date_to', 'To', FMT_DATE, width=0.8),
    column('status', 'Status', width=0.8),
    column('total_actual', 'Actual', FMT_MONEY, width=0.9),
    column('total_absorbed', 'Absorbed', FMT_MONEY, width=0.9),
    column('total_variance', 'Variance', FMT_MONEY, width=0.9),
]


def _position(variance):
    if variance > 0:
        return 'Under-absorbed'
    if variance < 0:
        return 'Over-absorbed'
    return 'Even'


def absorption_rows(company, date_from, date_to):
    """``(rows, not_configured_kinds)`` from ``overhead_true_up_service.compute`` (raises when not set up)."""
    from production.costing.models import AbsorptionKind
    from production.costing.utils.overhead_true_up_service import compute
    result = compute(company, date_from, date_to)
    labels = dict(AbsorptionKind.choices)
    rows = [{'cost_center': r['cost_center'].cost_center_name, 'cost_center_id': str(r['cost_center'].pk),
             'kind': labels[r['kind']], 'kind_code': r['kind'], 'actual_amount': r['actual_amount'],
             'absorbed_amount': r['absorbed_amount'], 'variance': r['variance'],
             'position': _position(r['variance']), 'pending_amount': r['pending_amount']}
            for r in result['lines']]
    return rows, [labels[k] for k in result['not_configured']]


def by_kind(rows):
    groups = {}
    for r in rows:
        g = groups.setdefault(r['kind_code'], {'label': r['kind'], 'actual_amount': ZERO, 'absorbed_amount': ZERO,
                                                'variance': ZERO})
        for key in ('actual_amount', 'absorbed_amount', 'variance'):
            g[key] += r[key]
    return list(groups.values())


class AbsorptionReport(BaseProductionReport):
    REPORT_NAME = 'Absorption vs Actual'
    SHEET_TITLE = 'Absorption'

    def build(self, params):
        from production.costing.models import OverheadTrueUpRun, TrueUpStatus
        ctx = self.ctx
        company = ctx.resolve_company(params)
        date_from, date_to = ctx.date_range(params, default_days=30)
        info = info_section({
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'actual spend': 'The spend accounts in Production Configuration, on the plants\' cost centers '
                            '(production vouchers excluded)',
            'absorbed': 'Credits to the absorbed labour / machine / overhead accounts (true-up vouchers excluded)',
            'counted': 'Posted vouchers and vouchers awaiting posting (shown separately)',
        })
        try:
            rows, not_configured = absorption_rows(company, date_from, date_to)
        except ValidationError as e:
            message = ' '.join(e.messages)
            return {'company': company, 'sub_title': f'{fmt_date(date_from)} – {fmt_date(date_to)}',
                    'sections': [info, note_section(message, header='Nothing to compare yet')]}
        runs = [{'run_no': r.run_no, 'date_from': r.date_from, 'date_to': r.date_to,
                 'status': r.get_status_display(), 'total_actual': r.total_actual,
                 'total_absorbed': r.total_absorbed, 'total_variance': r.total_variance}
                for r in OverheadTrueUpRun.objects.filter(company=company, date_from__lte=date_to,
                                                         date_to__gte=date_from)
                .exclude(status=TrueUpStatus.CANCELLED).order_by('date_from')]
        actual = sum((r['actual_amount'] for r in rows), ZERO)
        absorbed = sum((r['absorbed_amount'] for r in rows), ZERO)
        variance = actual - absorbed
        sections = [
            cards_section([
                card('Actual Spend', fmt_number(actual), color='primary', excel_sum='actual_amount'),
                card('Absorbed', fmt_number(absorbed), color='info', excel_sum='absorbed_amount'),
                card('Under / (Over)', fmt_number(variance), color='danger' if variance > 0 else 'success',
                     excel_sum='variance'),
                card('Awaiting Posting', fmt_number(sum((abs(r['pending_amount']) for r in rows), ZERO)),
                     color='warning'),
            ]),
            info,
        ]
        if not_configured:
            sections.append(note_section(
                f"Absorbed {', '.join(not_configured).lower()} has no spend accounts in Production Configuration, "
                'so it is left out.', header='Not compared'))
        sections += [
            breakdown_section(
                header='By kind', rows=by_kind(rows),
                columns=[column('label', 'Kind', width=1.4), column('actual_amount', 'Actual', FMT_MONEY, width=1.0),
                         column('absorbed_amount', 'Absorbed', FMT_MONEY, width=1.0),
                         column('variance', 'Under / (Over)', FMT_MONEY, width=1.0)],
                chart=chart('grouped_bar', 'label', None, title='Actual vs absorbed',
                            series=[('actual_amount', 'Actual'), ('absorbed_amount', 'Absorbed')]),
                empty_text='No plant spend or absorption in this period.'),
            table_section(header='By plant cost center', columns=COLUMNS, rows=rows,
                          totals={'actual_amount': 'sum', 'absorbed_amount': 'sum', 'variance': 'sum',
                                  'pending_amount': 'sum'},
                          empty_text='No plant spend or absorption in this period.'),
            table_section(header='Overhead true-ups in the period', columns=RUN_COLUMNS, rows=runs,
                          empty_text='No overhead true-up has been run for this period.'),
        ]
        return {'company': company, 'sub_title': f'{fmt_date(date_from)} – {fmt_date(date_to)}',
                'sections': sections}
