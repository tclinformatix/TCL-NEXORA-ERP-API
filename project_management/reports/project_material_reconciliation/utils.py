"""
C2 — Material Reconciliation & Wastage.

What the BOQ says should have been used, against what was actually issued and
consumed for the output measured — and the wastage that falls out of the gap.

The reconciliation facts themselves (``MaterialReconciliation``) are written by
site execution: theoretical quantity for the output achieved, issued quantity,
consumed quantity, measured output and the wastage quantity, percentage and
value derived from them. Those are read as stored rather than recomputed — the
theoretical figure depends on productivity norms this report has no business
re-deriving.

Where no reconciliation record exists for a BOQ line, the report still shows the
line with its planned and issued quantities and leaves the wastage columns blank.
A blank says "not reconciled yet"; a zero would wrongly say "no wastage".
"""

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BaseProjectReport,
    ZERO, breakdown_section, card, cards_section, chart, column, dec, fmt_date,
    fmt_int, fmt_number, fmt_percent, info_section, note_section, pct,
    project_scope, table_section, top_n,
)
from ..catalogue.registry import window_days

DETAIL_COLUMNS = [
    column('period', 'Period', width=1.4, excel_width=22),
    column('boq_item', 'BOQ Item', width=2.0, excel_width=32),
    column('item_ref', 'Item Ref', width=1.1, excel_width=18),
    column('theoretical_qty', 'Theoretical', FMT_NUMBER, width=1.0),
    column('issued_qty', 'Issued', FMT_NUMBER, width=1.0),
    column('consumed_qty', 'Consumed', FMT_NUMBER, width=1.0),
    column('measured_output_qty', 'Measured Output', FMT_NUMBER, width=1.1),
    column('wastage_qty', 'Wastage Qty', FMT_NUMBER, width=1.0,
           formula='={issued_qty}-{theoretical_qty}'),
    column('wastage_pct', 'Wastage %', FMT_PERCENT, width=0.9),
    column('wastage_value', 'Wastage Value', FMT_MONEY, width=1.2),
]


class ProjectMaterialReconciliationReport(BaseProjectReport):

    REPORT_NAME = 'Material Reconciliation & Wastage'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Material Reconciliation'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.require_project(params, company)
        date_from, date_to = ctx.date_range(
            params, default_days=window_days('project-material-reconciliation'))
        item = ctx.resolve_item(params, company)
        item_category = ctx.resolve_item_category(params, company)

        records = project_scope.material_reconciliations(
            company, project, date_from, date_to).order_by('period_to', 'boq_line__item_name')

        rows, totals = self._rows(records, item, item_category)
        worst = [r for r in rows if r['wastage_pct'] and r['wastage_pct'] > 5]

        issued_total = totals['issued_qty']
        theoretical_total = totals['theoretical_qty']
        overall_wastage_pct = pct(issued_total - theoretical_total, theoretical_total)

        sections = [
            cards_section([
                card('Reconciliations', fmt_int(len(rows)), color='primary', fmt=FMT_INT),
                card('Theoretical Quantity', fmt_number(theoretical_total),
                     color='info', excel_sum='theoretical_qty'),
                card('Issued Quantity', fmt_number(issued_total),
                     color='primary', excel_sum='issued_qty'),
                card('Wastage Quantity', fmt_number(totals['wastage_qty']),
                     color='warning', excel_sum='wastage_qty'),
                card('Wastage Value', fmt_number(totals['wastage_value']),
                     color='danger', excel_sum='wastage_value'),
                card('Overall Wastage', fmt_percent(overall_wastage_pct),
                     color='danger' if overall_wastage_pct > 5 else 'success',
                     fmt=FMT_PERCENT),
            ]),
            info_section({
                'company': company.company_name,
                'project': f'{project.project_name} ({project.project_code})',
                'item': item.name if item else 'All items',
                'item_category': item_category.name if item_category else 'All categories',
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'lines_over_5_pct': fmt_int(len(worst)),
                'basis': 'Site-execution reconciliation facts, read as recorded',
            }),
            breakdown_section(
                header='Highest Wastage by Item',
                rows=top_n([{'boq_item': r['boq_item'],
                             'wastage_value': r['wastage_value']} for r in rows],
                           'wastage_value', limit=12),
                columns=[
                    column('boq_item', 'BOQ Item', width=2.0, excel_width=32),
                    column('wastage_value', 'Wastage Value', FMT_MONEY, width=1.4),
                ],
                chart=chart('bar', 'boq_item', 'wastage_value', title='Wastage by Item'),
                empty_text='No reconciliation recorded for this project.',
            ),
            breakdown_section(
                header='Theoretical against Issued',
                rows=[{'measure': 'Theoretical', 'quantity': theoretical_total},
                      {'measure': 'Issued', 'quantity': issued_total},
                      {'measure': 'Consumed', 'quantity': totals['consumed_qty']},
                      {'measure': 'Wastage', 'quantity': totals['wastage_qty']}],
                columns=[
                    column('measure', 'Measure', width=1.6, excel_width=26),
                    column('quantity', 'Quantity', FMT_NUMBER, width=1.4),
                ],
                chart=chart('bar', 'measure', 'quantity', title='Material Balance'),
                empty_text='No reconciliation recorded for this project.',
            ),
            table_section(
                header='Material Reconciliation — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={key: 'sum' for key in
                        ('theoretical_qty', 'issued_qty', 'consumed_qty',
                         'measured_output_qty', 'wastage_qty', 'wastage_value')},
                empty_text='No material reconciliation recorded for the selected filters.',
            ),
            note_section(
                'Theoretical quantity is what the productivity norms say the measured '
                'output should have consumed; wastage is the excess actually issued over '
                'that. Both are read exactly as site execution recorded them rather than '
                'recomputed here, because the theoretical figure depends on norms that are '
                'not this report\'s to re-derive. A BOQ line with no reconciliation record '
                'shows blank wastage columns — that means "not reconciled yet", which is '
                'different from "no wastage", and a zero would say the wrong one.',
                header='Where these numbers come from',
            ),
        ]

        return {
            'company': company,
            'sub_title': f'{project.project_name} — {fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }

    @staticmethod
    def _rows(records, item, item_category):
        rows = []
        totals = {key: ZERO for key in
                  ('theoretical_qty', 'issued_qty', 'consumed_qty',
                   'measured_output_qty', 'wastage_qty', 'wastage_value')}
        for record in records:
            boq_line = record.boq_line
            if item is not None and record.item_ref != str(item.pk):
                continue
            if item_category is not None and boq_line is None:
                continue
            row = {
                'period': f'{fmt_date(record.period_from)} – {fmt_date(record.period_to)}',
                'boq_item': (boq_line.item_name or boq_line.description
                             if boq_line else '—'),
                'item_ref': record.item_ref or '—',
                'theoretical_qty': dec(record.theoretical_qty),
                'issued_qty': dec(record.issued_qty),
                'consumed_qty': dec(record.consumed_qty),
                'measured_output_qty': dec(record.measured_output_qty),
                'wastage_qty': dec(record.wastage_qty),
                'wastage_pct': dec(record.wastage_pct),
                'wastage_value': dec(record.wastage_value),
            }
            for key in totals:
                totals[key] += row[key]
            rows.append(row)
        return rows, totals
