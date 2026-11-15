"""Work-Center Utilisation — hours used against hours available (hours per day × the working days)."""
from ..base import (
    FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseProductionReport, ZERO,
    breakdown_section, card, cards_section, chart, column, fmt_date, fmt_int, fmt_number, fmt_percent,
    info_section, table_section,
)
from ..base.rows import pct, utilisation_rows

COLUMNS = [
    column('code', 'Code', width=0.8),
    column('name', 'Work Center', width=1.4, excel_width=28),
    column('kind', 'Kind', width=0.8),
    column('parent', 'Inside', width=1.0),
    column('working_days', 'Working Days', width=0.8),
    column('days', 'Days', 'int', width=0.4),
    column('hours_per_day', 'Hours/Day', FMT_NUMBER, width=0.6),
    column('available_hours', 'Available h', FMT_NUMBER, width=0.8),
    column('labour_hours', 'Labour h', FMT_NUMBER, width=0.7),
    column('machine_hours', 'Machine h', FMT_NUMBER, width=0.7),
    column('used_hours', 'Used h', FMT_NUMBER, width=0.7),
    column('utilisation_percent', 'Utilisation %', FMT_PERCENT, width=0.7),
    column('output_quantity', 'Output', FMT_NUMBER, width=0.7),
    column('absorbed', 'Absorbed', FMT_MONEY, width=0.8),
]


def utilisation_summary(rows):
    available = sum((r['available_hours'] for r in rows), ZERO)
    used = sum((r['used_hours'] for r in rows), ZERO)
    return {'available_hours': available, 'used_hours': used, 'utilisation_percent': pct(used, available),
            'absorbed': sum((r['absorbed'] for r in rows), ZERO)}


class WorkCenterUtilisationReport(BaseProductionReport):
    REPORT_NAME = 'Work-Center Utilisation'
    SHEET_TITLE = 'Utilisation'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        work_center = ctx.resolve_work_center(params, company)
        date_from, date_to = ctx.date_range(params, default_days=30)
        rows = utilisation_rows(company, date_from, date_to, work_center=work_center)
        s = utilisation_summary(rows)
        sections = [
            cards_section([
                card('Utilisation', fmt_percent(s['utilisation_percent']) if s['utilisation_percent'] is not None
                     else '—', color='primary', fmt='text'),
                card('Hours Used', fmt_number(s['used_hours']), color='success', excel_sum='used_hours'),
                card('Hours Available', fmt_number(s['available_hours']), color='info',
                     excel_sum='available_hours'),
                card('Work Centers', fmt_int(len(rows)), color='secondary', fmt='int'),
            ]),
            info_section({
                'company': company.company_name,
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'available hours': 'Hours per day × the work center\'s working days in the period (set on each '
                                   'work center)',
                'hours used': 'Each posted log\'s machine hours, or its labour hours when it has none; a work '
                              'center that logs output only converts it through its capacity per hour',
                'note': 'A plant and the machines inside it are separate rows — each counts its own logs',
            }),
            breakdown_section(
                header='Utilisation by work center', rows=[{**r, 'label': r['name']} for r in rows],
                columns=[column('label', 'Work Center', width=1.8),
                         column('used_hours', 'Used h', FMT_NUMBER, width=0.8),
                         column('available_hours', 'Available h', FMT_NUMBER, width=0.8),
                         column('utilisation_percent', 'Utilisation %', FMT_PERCENT, width=0.8)],
                chart=chart('bar', 'label', 'utilisation_percent', title='Utilisation %'),
                empty_text='No work centers.'),
            table_section(header='Work centers', columns=COLUMNS, rows=rows,
                          totals={'available_hours': 'sum', 'labour_hours': 'sum', 'machine_hours': 'sum',
                                  'used_hours': 'sum', 'absorbed': 'sum'},
                          empty_text='No work centers.'),
        ]
        return {'company': company, 'sub_title': f'{fmt_date(date_from)} – {fmt_date(date_to)}',
                'sections': sections}
