"""
C4 — Requisition to Fulfilment.

Each requisitioned line followed through the chain — requisitioned, ordered,
received, issued — with the shortfall still outstanding at each stage, banded
Project ▸ Division (Project Work).

``RequisitionLineItem`` already carries all four quantities as maintained
columns, so the stages are read rather than re-derived by joining back to
purchase orders and issues. That keeps this report consistent with the
requisition module's own fulfilment views, which read the same columns.

Draft requisitions are excluded by default: a draft is not yet a demand on
anything, and including it overstates every outstanding figure.
"""

from django.db.models import Q

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseProjectReport,
    ZERO, breakdown_section, card, cards_section, chart, column, dec, fmt_date,
    fmt_int, fmt_number, group_row, info_section, note_section, pct,
    project_scope, subtotal_row, table_section,
)
from ..catalogue.registry import window_days

COMMITTED_STATUSES = ('SUBMITTED', 'APPROVED', 'RECIEVED')

DETAIL_COLUMNS = [
    column('requisition_no', 'Requisition', width=1.2, excel_width=20),
    column('date', 'Date', FMT_DATE, width=0.9, excel_width=13),
    column('status', 'Status', width=0.9, align='center', excel_width=14),
    column('item', 'Item', width=1.9, excel_width=30),
    column('uom', 'UoM', width=0.5, align='center', excel_width=8),
    column('requisition_qty', 'Requisitioned', FMT_NUMBER, width=1.0),
    column('ordered_qty', 'Ordered', FMT_NUMBER, width=0.9),
    column('received_qty', 'Received', FMT_NUMBER, width=0.9),
    column('issued_qty', 'Issued', FMT_NUMBER, width=0.9),
    column('shortfall_qty', 'Not Yet Issued', FMT_NUMBER, width=1.1,
           formula='={requisition_qty}-{issued_qty}'),
    column('line_total', 'Value', FMT_MONEY, width=1.2),
    column('fulfilled_pct', '% Fulfilled', FMT_PERCENT, width=0.9,
           formula='=IF({requisition_qty}=0,0,{issued_qty}/{requisition_qty}*100)'),
]


class ProjectRequisitionFulfilmentReport(BaseProjectReport):

    REPORT_NAME = 'Requisition to Fulfilment'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Requisition Fulfilment'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        date_from, date_to = ctx.date_range(
            params, default_days=window_days('project-requisition-fulfilment'))
        work, work_ids = ctx.resolve_project_work(params, company, project)
        include_draft = ctx.include_draft(params)
        search = ctx.search(params)

        statuses = list(COMMITTED_STATUSES) + (['DRAFT'] if include_draft else [])
        lines = project_scope.requisition_lines(
            company, project, project_work_ids=work_ids,
            date_from=date_from, date_to=date_to, statuses=statuses)
        if search:
            lines = lines.filter(
                Q(requisition__requisition_no__icontains=search)
                | Q(requisition_item__name__icontains=search))
        lines = lines.order_by('requisition__project__project_name',
                               'project_work__project_work_name',
                               'requisition__created_at')

        rows, totals, flat = self._banded(list(lines))

        stages = [
            {'stage': 'Requisitioned', 'quantity': totals['requisition_qty']},
            {'stage': 'Ordered', 'quantity': totals['ordered_qty']},
            {'stage': 'Received', 'quantity': totals['received_qty']},
            {'stage': 'Issued', 'quantity': totals['issued_qty']},
        ]

        sections = [
            cards_section([
                card('Requisition Lines', fmt_int(len(flat)), color='primary', fmt=FMT_INT),
                card('Requisitioned Qty', fmt_number(totals['requisition_qty']),
                     color='info', excel_sum='requisition_qty'),
                card('Issued Qty', fmt_number(totals['issued_qty']),
                     color='success', excel_sum='issued_qty'),
                card('Not Yet Issued', fmt_number(totals['shortfall_qty']),
                     color='warning', excel_sum='shortfall_qty'),
                card('Requisitioned Value', fmt_number(totals['line_total']),
                     color='primary', excel_sum='line_total'),
                card('Fulfilled', fmt_number(pct(totals['issued_qty'],
                                                 totals['requisition_qty'])),
                     color='success', fmt=FMT_PERCENT),
            ]),
            info_section({
                'company': company.company_name,
                'project': (f'{project.project_name} ({project.project_code})'
                            if project else 'All projects'),
                'project_work': work.project_work_name if work else 'All divisions',
                'subtree': ('Selected division and everything below it' if work_ids
                            else 'All divisions'),
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'statuses': ', '.join(statuses),
                'search': search or '—',
            }),
            breakdown_section(
                header='The Fulfilment Chain',
                rows=stages,
                columns=[
                    column('stage', 'Stage', width=1.6, excel_width=26),
                    column('quantity', 'Quantity', FMT_NUMBER, width=1.4),
                ],
                chart=chart('bar', 'stage', 'quantity', title='Requisition to Issue'),
                empty_text='No requisition line for the selected filters.',
            ),
            breakdown_section(
                header='Outstanding by Division',
                rows=self._group(flat, 'project_work'),
                columns=[
                    column('project_work', 'Division', width=1.8, excel_width=28),
                    column('requisition_qty', 'Requisitioned', FMT_NUMBER, width=1.1),
                    column('issued_qty', 'Issued', FMT_NUMBER, width=1.1),
                    column('shortfall_qty', 'Outstanding', FMT_NUMBER, width=1.1),
                ],
                chart=chart('stacked_bar', 'project_work', None,
                            title='Issued against Outstanding',
                            series=[('issued_qty', 'Issued'),
                                    ('shortfall_qty', 'Outstanding')]),
                totals={'requisition_qty': 'sum', 'issued_qty': 'sum',
                        'shortfall_qty': 'sum'},
                empty_text='No requisition line for the selected filters.',
            ),
            table_section(
                header='Requisition Fulfilment — Project ▸ Division',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={key: 'sum' for key in
                        ('requisition_qty', 'ordered_qty', 'received_qty',
                         'issued_qty', 'shortfall_qty', 'line_total')},
                grouped=True,
                empty_text='No requisition line for the selected filters.',
            ),
            note_section(
                'The four stage quantities are read from the requisition line itself, '
                'which the requisition module maintains as the chain progresses — this '
                'report does not re-derive them from purchase orders and issues, so it '
                'agrees with the requisition module\'s own fulfilment views. Drafts are '
                'excluded unless asked for: a draft requisition is not yet a demand on '
                'anything, and counting it would overstate everything outstanding.',
                header='Where the stage quantities come from',
            ),
        ]

        scope = project.project_name if project else 'All projects'
        return {
            'company': company,
            'sub_title': f'{scope} — {fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }

    # ── helpers ─────────────────────────────────────────────────────────────

    @classmethod
    def _banded(cls, lines):
        rows, flat = [], []
        keys = ('requisition_qty', 'ordered_qty', 'received_qty', 'issued_qty',
                'shortfall_qty', 'line_total')
        totals = {key: ZERO for key in keys}
        current_project = current_work = None
        project_totals = work_totals = None
        project_label = work_label = ''

        def close(level, label, bucket):
            if bucket is not None:
                rows.append(subtotal_row(f'Total — {label}', dict(bucket), level=level))

        for line in lines:
            requisition = line.requisition
            project_name = (requisition.project.project_name
                            if requisition.project_id else 'No project')
            work_name = (line.project_work.project_work_name
                         if line.project_work_id else 'No division')

            if project_name != current_project:
                close(1, work_label, work_totals)
                close(0, project_label, project_totals)
                current_project, current_work = project_name, None
                project_label = project_name
                project_totals = {key: ZERO for key in keys}
                rows.append(group_row(project_name, level=0))
            if work_name != current_work:
                close(1, work_label, work_totals)
                current_work = work_name
                work_label = work_name
                work_totals = {key: ZERO for key in keys}
                rows.append(group_row(work_name, level=1))

            row = cls._row(line, requisition, work_name)
            rows.append(row)
            flat.append(row)
            for key in keys:
                totals[key] += row[key]
                project_totals[key] += row[key]
                work_totals[key] += row[key]

        close(1, work_label, work_totals)
        close(0, project_label, project_totals)
        if rows:
            rows.append(subtotal_row('Grand Total', dict(totals), level=0, grand=True))
        return rows, totals, flat

    @staticmethod
    def _row(line, requisition, work_name):
        requisition_qty = dec(line.requisition_quantity)
        issued_qty = dec(line.issued_quantity)
        return {
            'requisition_no': requisition.requisition_no,
            'date': requisition.created_at.date() if requisition.created_at else None,
            'status': requisition.get_requisition_status_display(),
            'item': (line.requisition_item.name if line.requisition_item_id else '—'),
            'uom': line.unit.symbol if line.unit_id else '',
            'requisition_qty': requisition_qty,
            'ordered_qty': dec(line.ordered_quantity),
            'received_qty': dec(line.received_quantity),
            'issued_qty': issued_qty,
            'shortfall_qty': requisition_qty - issued_qty,
            'line_total': dec(line.line_total),
            'fulfilled_pct': pct(issued_qty, requisition_qty),
            'project_work': work_name,
        }

    @staticmethod
    def _group(rows, key):
        grouped = {}
        for row in rows:
            bucket = grouped.setdefault(row[key], {
                key: row[key], 'requisition_qty': ZERO, 'issued_qty': ZERO,
                'shortfall_qty': ZERO})
            for metric in ('requisition_qty', 'issued_qty', 'shortfall_qty'):
                bucket[metric] += row[metric]
        return sorted(grouped.values(), key=lambda r: r['shortfall_qty'], reverse=True)
