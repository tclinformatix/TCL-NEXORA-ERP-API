"""
E3 — Requisition Trend.

Count and value per day / week / month, plus approved-vs-rejected volume, so
a spike or a slump is visible before it shows up anywhere else.
"""

from django.db.models import Count, Sum, Value
from django.db.models.functions import Coalesce, TruncDay, TruncMonth, TruncWeek

from ..base import (
    FMT_INT, FMT_MONEY, BaseRequisitionReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, table_section,
)
from ..catalogue.registry import window_days

TRUNC_FUNCS = {'day': TruncDay, 'week': TruncWeek, 'month': TruncMonth}

DETAIL_COLUMNS = [
    column('period_label', 'Period', width=1.2, excel_width=18),
    column('count', 'Requisitions', FMT_INT, width=1.0),
    column('value', 'Value', FMT_MONEY, width=1.2),
    column('approved', 'Approved', FMT_INT, width=0.9),
    column('rejected', 'Rejected', FMT_INT, width=0.9),
]


class TrendReport(BaseRequisitionReport):

    REPORT_NAME = 'Requisition Trend'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Requisition Trend'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        period = (params.get('period') or 'month').strip().lower()
        trunc = TRUNC_FUNCS.get(period, TruncMonth)
        date_from, date_to = ctx.date_range(params, default_days=window_days('trend'))

        requisitions = ctx.base_queryset(company).filter(
            created_at__date__gte=date_from, created_at__date__lte=date_to)
        if project:
            requisitions = requisitions.filter(project=project)

        overall = list(requisitions.annotate(bucket=trunc('created_at'))
                       .values('bucket')
                       .annotate(count=Count('id', distinct=True),
                                 value=Coalesce(Sum('line_items__line_total'), Value(ZERO)))
                       .order_by('bucket'))

        by_status = list(requisitions.annotate(bucket=trunc('created_at'))
                         .values('bucket', 'requisition_status')
                         .annotate(count=Count('id', distinct=True))
                         .order_by('bucket'))
        status_by_bucket = {}
        for row in by_status:
            entry = status_by_bucket.setdefault(row['bucket'], {'approved': 0, 'rejected': 0})
            if row['requisition_status'] == 'APPROVED':
                entry['approved'] += row['count']
            elif row['requisition_status'] == 'REJECTED':
                entry['rejected'] += row['count']

        rows = []
        for row in overall:
            bucket = row['bucket']
            counts = status_by_bucket.get(bucket, {'approved': 0, 'rejected': 0})
            rows.append({
                'period_label': fmt_date(bucket.date() if hasattr(bucket, 'date') else bucket),
                'count': row['count'],
                'value': row['value'],
                'approved': counts['approved'],
                'rejected': counts['rejected'],
            })

        total_count = sum(r['count'] for r in rows)
        total_value = sum((r['value'] for r in rows), ZERO)

        info = {
            'company': company.company_name,
            'period_window': f'{fmt_date(date_from)} to {fmt_date(date_to)} (Created Date)',
            'bucket': period.title(),
            'project': (project.short_name or project.project_name) if project else 'All Projects',
        }

        sections = [
            cards_section([
                card('Requisitions', fmt_int(total_count), color='primary', fmt=FMT_INT),
                card('Total Value', fmt_number(total_value), color='success'),
                card('Periods', fmt_int(len(rows)), color='info', fmt=FMT_INT),
            ]),
            info_section(info),
            breakdown_section(
                header='Volume & Value Trend',
                rows=rows,
                columns=[column('period_label', 'Period', width=1.2, excel_width=18),
                        column('count', 'Requisitions', FMT_INT, width=1.0),
                        column('value', 'Value', FMT_MONEY, width=1.2)],
                chart=chart('line', 'period_label', 'value', title='Value Trend'),
                totals={'count': 'sum', 'value': 'sum'},
            ),
            breakdown_section(
                header='Approved vs Rejected',
                rows=rows,
                columns=[column('period_label', 'Period', width=1.2, excel_width=18),
                        column('approved', 'Approved', FMT_INT, width=1.0),
                        column('rejected', 'Rejected', FMT_INT, width=1.0)],
                chart=chart('grouped_bar', 'period_label', None,
                           title='Approved vs Rejected',
                           series=[('approved', 'Approved'), ('rejected', 'Rejected')]),
                totals={'approved': 'sum', 'rejected': 'sum'},
            ),
            table_section(
                header='Requisition Trend — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'count': 'sum', 'value': 'sum', 'approved': 'sum', 'rejected': 'sum'},
                empty_text='No requisitions were created in the selected period.',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)} ({period.title()})'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
