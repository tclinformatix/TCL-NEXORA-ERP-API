"""
B4 — Material Issue / Consumption.

Answers *"where did the material go, and how was the spend treated?"*

Read from approved Material Issues rather than the ledger, because the question
is about the issuing document — its project, cost centre and the accounting
treatment of the consumption:

* **WIP** — a project-tagged issue of a budgeted (BOQ-linked) item is capitalised
  to work in progress and later relieved to COGS.
* **Direct Cost** — a project-tagged issue of a general (non-budget) item is
  expensed straight to the project.
* **COGS** — a non-project issue goes directly to cost of goods sold.

Reversed issues are excluded so consumption is never overstated.
"""

from django.db.models import Q

from inventory_management.material_issue.models import MaterialIssueLineItem, MaterialIssueStatus
from inventory_management.material_issue.utils.material_issue_boq_service import (
    resolve_consumption_treatment,
)

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, BaseInventoryReport, ZERO,
    breakdown_section, card, cards_section, chart, column, countif,
    fmt_date, fmt_int, fmt_number, info_section, note_section, sumif,
    table_section, to_decimal,
)

# Labels for the three GL treatments resolve_consumption_treatment returns.
TREATMENT_LABELS = {
    'WIP': 'WIP (capitalised to project)',
    'DIRECT_COST': 'Direct Cost (project expense)',
    'COGS': 'COGS (non-project)',
}
WIP = TREATMENT_LABELS['WIP']

DETAIL_COLUMNS = [
    column('issue_no', 'Issue No', width=1.3, excel_width=20),
    column('date', 'Date', 'date', width=0.9),
    column('warehouse', 'Warehouse', width=1.3, excel_width=20),
    column('project', 'Project', width=1.6, excel_width=24),
    column('cost_center', 'Cost Center', width=1.3, excel_width=20),
    column('item_name', 'Item', width=1.9, excel_width=28),
    column('sku', 'SKU', width=1.0, excel_width=16),
    column('treatment', 'Cost Treatment', width=1.6, align='center', excel_width=24),
    column('source', 'Source', width=1.1, excel_width=18),
    column('quantity', 'Quantity', FMT_NUMBER, width=1.0),
    column('unit_cost', 'Unit Cost', FMT_MONEY, width=1.0),
    column('total_cost', 'Total Cost', FMT_MONEY, width=1.1,
           formula='={quantity}*{unit_cost}'),
]


class ConsumptionReport(BaseInventoryReport):

    REPORT_NAME = 'Material Consumption'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Consumption'

    @staticmethod
    def _treatment(line):
        """
        The posting engine's own rule, not a copy of it — so the report can never
        disagree with the voucher the issue actually raised.
        """
        treatment = resolve_consumption_treatment(line.material_issue, line)
        return TREATMENT_LABELS.get(treatment, treatment)

    @staticmethod
    def _source(line):
        if line.grn_line_id:
            grn = getattr(getattr(line, 'grn_line', None), 'grn', None)
            return f'GRN {grn.grn_no}' if grn else 'GRN'
        if line.requisition_line_id:
            return 'Requisition'
        return 'Free issue'

    def _queryset(self, params, company, date_from, date_to):
        queryset = (MaterialIssueLineItem.objects
                    .filter(material_issue__company=company,
                            material_issue__status=MaterialIssueStatus.APPROVED,
                            material_issue__is_reversed=False,
                            material_issue__issue_date__gte=date_from,
                            material_issue__issue_date__lte=date_to)
                    .select_related('material_issue', 'material_issue__warehouse',
                                    'material_issue__project', 'material_issue__cost_center',
                                    'item', 'grn_line__grn',
                                    'requisition_line__boq_budgeting_line',
                                    'purchase_order_line__tagged_requisition_line__boq_budgeting_line'))

        warehouse = self.ctx.resolve_warehouse(params, company)
        if warehouse:
            queryset = queryset.filter(material_issue__warehouse=warehouse)
        category = self.ctx.resolve_category(params, company)
        if category:
            queryset = queryset.filter(item__sub_category__category=category)
        search = (params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(item__name__icontains=search) | Q(item__sku__icontains=search))
        return queryset.order_by('-material_issue__issue_date', 'material_issue__issue_no',
                                 'line_no'), warehouse, category

    def _rows(self, queryset):
        rows = []
        for line in queryset:
            issue = line.material_issue
            rows.append({
                'issue_no': issue.issue_no,
                'date': issue.issue_date,
                'warehouse': issue.warehouse.name,
                'project': getattr(issue.project, 'project_name', '') or '—',
                'cost_center': getattr(issue.cost_center, 'name', '') or '—',
                'item_name': line.item.name,
                'sku': line.item.sku,
                'treatment': self._treatment(line),
                'source': self._source(line),
                'quantity': line.quantity or ZERO,
                'unit_cost': line.unit_cost or ZERO,
                'total_cost': line.total_cost or ZERO,
            })
        return rows

    @staticmethod
    def _roll_up(rows, key, label_key):
        buckets = {}
        for row in rows:
            entry = buckets.setdefault(row[key], {
                label_key: row[key], 'lines': 0, 'quantity': ZERO, 'value': ZERO})
            entry['lines'] += 1
            entry['quantity'] += to_decimal(row['quantity'])
            entry['value'] += to_decimal(row['total_cost'])
        return sorted(buckets.values(), key=lambda entry: entry['value'], reverse=True)

    def _breakdown(self, rows, header, key, label, chart_kind):
        return breakdown_section(
            header=header,
            rows=self._roll_up(rows, key, key),
            columns=[
                column(key, label, width=1.8, excel_width=28),
                column('lines', 'Lines', FMT_INT, width=0.7,
                       excel_agg=countif(key, key)),
                column('quantity', 'Quantity', FMT_NUMBER, width=1.1,
                       excel_agg=sumif(key, key, 'quantity')),
                column('value', 'Value', FMT_MONEY, width=1.2,
                       excel_agg=sumif(key, key, 'total_cost')),
            ],
            chart=chart(chart_kind, key, 'value', title=header),
            share_column='value',
            totals={'quantity': 'sum', 'value': 'sum'},
        )

    def build(self, params):
        company = self.ctx.resolve_company(params)
        date_from, date_to = self.ctx.date_range(params, default_days=30)
        queryset, warehouse, category = self._queryset(params, company, date_from, date_to)
        rows = self._rows(queryset)

        total_value = sum((to_decimal(row['total_cost']) for row in rows), ZERO)
        total_quantity = sum((to_decimal(row['quantity']) for row in rows), ZERO)
        by_treatment = {entry['treatment']: entry
                        for entry in self._roll_up(rows, 'treatment', 'treatment')}
        issue_count = queryset.values('material_issue_id').distinct().count()

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'item_category': category.name if category else 'All Categories',
            'item_search': (params.get('search') or '').strip() or '—',
            'approved_issues': fmt_int(issue_count),
            'issue_lines': fmt_int(len(rows)),
            'total_consumption_value': fmt_number(total_value),
        }

        sections = [
            cards_section([
                card('Approved Issues', fmt_int(issue_count), color='primary', fmt=FMT_INT),
                card('Quantity Consumed', fmt_number(total_quantity),
                     color='info', excel_sum='quantity'),
                card('Capitalised to WIP', fmt_number(by_treatment.get(WIP, {}).get('value', ZERO)),
                     color='success'),
                card('Total Consumption Value', fmt_number(total_value),
                     color='danger', excel_sum='total_cost'),
            ]),
            info_section(info),
            self._breakdown(rows, 'Consumption by Cost Treatment', 'treatment',
                            'Cost Treatment', 'donut'),
            self._breakdown(rows, 'Consumption by Project', 'project', 'Project', 'bar'),
            self._breakdown(rows, 'Consumption by Item', 'item_name', 'Item', 'bar'),
            self._breakdown(rows, 'Consumption by Warehouse', 'warehouse', 'Warehouse', 'bar'),
            table_section(
                header='Material Issues — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'quantity': 'sum', 'total_cost': 'sum'},
                empty_text='No approved material issues in the selected period.',
            ),
            note_section(
                'Only approved, un-reversed issues are counted, so this is consumption that '
                'actually stuck. Cost treatment follows the posting rule the issue engine applies: '
                'a project issue of a budgeted (requisition-linked) item is capitalised to WIP; a '
                'project issue of a general item is expensed to the project as Direct Cost; a '
                'non-project issue goes to COGS. The Source column shows the provenance the issue '
                'line was matched to — the receiving GRN where one is known.',
                header='What is counted, and how it is costed',
            ),
        ]

        sub_title = f'{fmt_date(date_from)} – {fmt_date(date_to)}'
        if warehouse:
            sub_title = f'{warehouse.name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
