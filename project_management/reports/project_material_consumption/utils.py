"""
C1 — Material Consumption Register.

Every material line issued to the project — item, quantity, unit cost and value,
store, date and the work it was issued against — banded
Project ▸ Project Work ▸ Item Category ▸ Item.

``MaterialIssue.project`` is a direct foreign key, so this is the cleanest
consumption route in the system: no cost-center hop, no requisition chain. Only
approved, unreversed issues count — a reversed issue is undone by its reversal
and counting both would double the consumption it was raised to correct.
"""

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_NUMBER, BaseProjectReport, ZERO,
    breakdown_section, card, cards_section, chart, column, dec, fmt_date, fmt_int,
    fmt_number, group_row, info_section, note_section, period_series,
    project_scope, subtotal_row, table_section, top_n,
)
from ..catalogue.registry import window_days

DETAIL_COLUMNS = [
    column('issue_no', 'Issue No', width=1.1, excel_width=18),
    column('date', 'Date', FMT_DATE, width=0.9, excel_width=13),
    column('item', 'Item', width=2.0, excel_width=32),
    column('sku', 'SKU', width=0.9, excel_width=16),
    column('uom', 'UoM', width=0.5, align='center', excel_width=8),
    column('quantity', 'Quantity', FMT_NUMBER, width=1.0),
    column('unit_cost', 'Unit Cost', FMT_MONEY, width=1.1),
    column('total_cost', 'Value', FMT_MONEY, width=1.2,
           formula='={quantity}*{unit_cost}'),
    column('cost_center', 'Cost Center', width=1.3, excel_width=22),
    column('status', 'Status', width=0.8, align='center', excel_width=13),
]


class ProjectMaterialConsumptionReport(BaseProjectReport):

    REPORT_NAME = 'Material Consumption Register'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Material Consumption'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        date_from, date_to = ctx.date_range(
            params, default_days=window_days('project-material-consumption'))
        item = ctx.resolve_item(params, company)
        item_category = ctx.resolve_item_category(params, company)
        search = ctx.search(params)

        lines = project_scope.material_issue_lines(
            company, project, date_from, date_to, item=item, item_category=item_category)
        if search:
            lines = self._search(lines, search)
        lines = lines.order_by(
            'material_issue__project__project_name',
            'item__sub_category__category__name', 'item__name',
            'material_issue__issue_date')

        rows, totals, flat = self._banded(list(lines))

        by_category = self._group(flat, 'category')
        by_item = self._group(flat, 'item')
        trend = period_series(lines, 'material_issue__issue_date',
                              {'value': 'total_cost'}, period='month')

        sections = [
            cards_section([
                card('Issue Lines', fmt_int(len(flat)), color='primary', fmt=FMT_INT),
                card('Total Quantity', fmt_number(totals['quantity']),
                     color='info', excel_sum='quantity'),
                card('Total Value', fmt_number(totals['total_cost']),
                     color='warning', excel_sum='total_cost'),
                card('Distinct Items', fmt_int(len(by_item)), color='primary', fmt=FMT_INT),
            ]),
            info_section({
                'company': company.company_name,
                'project': (f'{project.project_name} ({project.project_code})'
                            if project else 'All projects'),
                'item_category': item_category.name if item_category else 'All categories',
                'item': item.name if item else 'All items',
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'basis': 'Approved, unreversed material issues',
                'search': search or '—',
            }),
            breakdown_section(
                header='Consumption by Item Category',
                rows=by_category,
                columns=[
                    column('category', 'Item Category', width=1.8, excel_width=28),
                    column('quantity', 'Quantity', FMT_NUMBER, width=1.1),
                    column('total_cost', 'Value', FMT_MONEY, width=1.3),
                ],
                chart=chart('donut', 'category', 'total_cost', title='Consumption Mix'),
                share_column='total_cost',
                totals={'quantity': 'sum', 'total_cost': 'sum'},
                empty_text='No material issued for the selected filters.',
            ),
            breakdown_section(
                header='Where Consumption Concentrates',
                rows=top_n(by_item, 'total_cost', limit=15),
                columns=[
                    column('item', 'Item', width=2.0, excel_width=32),
                    column('quantity', 'Quantity', FMT_NUMBER, width=1.1),
                    column('total_cost', 'Value', FMT_MONEY, width=1.3),
                ],
                chart=chart('pareto', 'item', 'total_cost', title='Top Items by Value'),
                empty_text='No material issued for the selected filters.',
            ),
            breakdown_section(
                header='Consumption by Month',
                rows=trend,
                columns=[
                    column('period', 'Month', width=1.2, excel_width=18),
                    column('value', 'Value Issued', FMT_MONEY, width=1.4),
                ],
                chart=chart('line', 'period', 'value', title='Monthly Consumption'),
                totals={'value': 'sum'},
                empty_text='No material issued in the selected period.',
            ),
            table_section(
                header='Material Consumption — Project ▸ Category ▸ Item',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'quantity': 'sum', 'total_cost': 'sum'},
                grouped=True,
                empty_text='No material issued for the selected filters.',
            ),
            note_section(
                'Only approved issues are counted, and reversed ones are excluded — a '
                'reversal cancels its original, so including both would double the '
                'consumption the reversal exists to correct. Unit cost is the costed value '
                'at issue (weighted-average or FIFO layer, depending on the item), not the '
                'purchase price, which is why this value can differ from what the same '
                'item cost on a purchase order.',
                header='What counts as consumed',
            ),
        ]

        scope = project.project_name if project else 'All projects'
        return {
            'company': company,
            'sub_title': f'{scope} — {fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }

    # ── helpers ─────────────────────────────────────────────────────────────

    @staticmethod
    def _search(lines, search):
        from django.db.models import Q
        return lines.filter(
            Q(item__name__icontains=search) | Q(item__sku__icontains=search)
            | Q(material_issue__issue_no__icontains=search))

    @classmethod
    def _banded(cls, lines):
        """One ordered pass, banding on project then item category. Both banners
        close with their own subtotal, so the bands sum to the grand total."""
        rows, flat = [], []
        totals = {'quantity': ZERO, 'total_cost': ZERO}
        current_project = current_category = None
        project_totals = category_totals = None
        project_label = category_label = ''

        def close(level, label, bucket):
            if bucket is not None:
                rows.append(subtotal_row(f'Total — {label}', dict(bucket), level=level))

        for line in lines:
            issue = line.material_issue
            project_name = (issue.project.project_name if issue.project_id
                            else 'No project tagged')
            category = (line.item.sub_category.category.name
                        if line.item_id and line.item.sub_category_id else '—')

            if project_name != current_project:
                close(1, category_label, category_totals)
                close(0, project_label, project_totals)
                current_project, current_category = project_name, None
                project_label = project_name
                project_totals = {'quantity': ZERO, 'total_cost': ZERO}
                rows.append(group_row(project_name, level=0))
            if category != current_category:
                close(1, category_label, category_totals)
                current_category = category
                category_label = category
                category_totals = {'quantity': ZERO, 'total_cost': ZERO}
                rows.append(group_row(category, level=1))

            row = cls._row(line, issue, category)
            rows.append(row)
            flat.append(row)
            for key in totals:
                totals[key] += row[key]
                project_totals[key] += row[key]
                category_totals[key] += row[key]

        close(1, category_label, category_totals)
        close(0, project_label, project_totals)
        if rows:
            rows.append(subtotal_row('Grand Total', dict(totals), level=0, grand=True))
        return rows, totals, flat

    @staticmethod
    def _row(line, issue, category):
        return {
            'issue_no': issue.issue_no,
            'date': issue.issue_date,
            'item': line.item.name if line.item_id else '—',
            'sku': line.item.sku if line.item_id else '',
            'uom': (line.item.base_uom.symbol
                    if line.item_id and line.item.base_uom_id else ''),
            'quantity': dec(line.quantity),
            'unit_cost': dec(line.unit_cost),
            'total_cost': dec(line.total_cost),
            'cost_center': (issue.cost_center.cost_center_name
                            if issue.cost_center_id else '—'),
            'status': issue.get_status_display(),
            'category': category,
        }

    @staticmethod
    def _group(rows, key):
        grouped = {}
        for row in rows:
            bucket = grouped.setdefault(
                row[key], {key: row[key], 'quantity': ZERO, 'total_cost': ZERO})
            bucket['quantity'] += row['quantity']
            bucket['total_cost'] += row['total_cost']
        return sorted(grouped.values(), key=lambda r: r['total_cost'], reverse=True)
