"""
Sales Analysis — net sales by customer, item, item category, salesperson, region, project or month.

Built from the lines of posted invoices, debit notes and credit notes (``billing_lines``), so item
and quantity are available; credit notes subtract. Region is the customer's billing district
(``documents.customer_region``). Base currency, before VAT.
"""
from collections import OrderedDict

from django.core.exceptions import ValidationError

from ..base import (
    FMT_DATE, FMT_MONEY, FMT_NUMBER, BaseSalesReport, ZERO,
    breakdown_section, card, cards_section, chart, column, fmt_date, fmt_int, fmt_number, info_section,
    table_section,
)
from ..base.documents import billing_lines

DIMENSIONS = OrderedDict([
    ('customer', ('customer_name', 'Customer')),
    ('item', ('item_name', 'Item')),
    ('item_category', ('item_category', 'Item Category')),
    ('salesperson', ('salesperson', 'Salesperson')),
    ('region', ('region', 'Region')),
    ('project', ('project', 'Project')),
    ('month', ('month', 'Month')),
])
DEFAULT_DIMENSION = 'customer'

DETAIL_COLUMNS = [
    column('date', 'Date', FMT_DATE, width=0.8),
    column('number', 'Document', width=1.1, excel_width=20),
    column('customer_name', 'Customer', width=1.6, excel_width=30),
    column('item_name', 'Item', width=1.6, excel_width=30),
    column('salesperson', 'Salesperson', width=1.1, excel_width=20),
    column('region', 'Region', width=0.9, excel_width=16),
    column('quantity', 'Qty', FMT_NUMBER, width=0.8),
    column('uom', 'UoM', width=0.5),
    column('net', 'Net Sales', FMT_MONEY, width=1.0),
]


def period_months(date_from, date_to):
    """Every month label in the period, so a month trend keeps the months with no sales as zero."""
    labels, year, month = [], date_from.year, date_from.month
    while (year, month) <= (date_to.year, date_to.month):
        labels.append(date_from.replace(year=year, month=month, day=1).strftime('%b %Y'))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return labels


def _group(label):
    return {'label': label, 'net': ZERO, 'tax': ZERO, 'quantity': ZERO, 'documents': set(), 'lines': 0}


def summarise(lines, dimension, months=()):
    key_field, _ = DIMENSIONS[dimension]
    groups = OrderedDict((label, _group(label)) for label in months) if dimension == 'month' else OrderedDict()
    for line in lines:
        label = (line['date'].strftime('%b %Y') if dimension == 'month' else line[key_field]) or 'Unspecified'
        group = groups.setdefault(label, _group(label))
        group['net'] += line['net']
        group['tax'] += line['tax']
        group['quantity'] += line['quantity']
        group['documents'].add(line['id'])
        group['lines'] += 1
    rows = [{**g, 'documents': len(g['documents'])} for g in groups.values()]
    if dimension != 'month':
        rows.sort(key=lambda g: -g['net'])
    return rows


class SalesAnalysisReport(BaseSalesReport):

    REPORT_NAME = 'Sales Analysis'
    SHEET_TITLE = 'Sales Analysis'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        dimension = (params.get('group_by') or DEFAULT_DIMENSION).strip().lower()
        if dimension not in DIMENSIONS:
            raise ValidationError(f"'group_by' must be one of {list(DIMENSIONS)}.")
        customer = ctx.resolve_customer(params, company)
        salesperson = ctx.resolve_salesperson(params, company)
        item = ctx.resolve_item(params, company)
        category = ctx.resolve_item_category(params, company)
        date_from, date_to = ctx.date_range(params, default_days=90)
        lines = billing_lines(company, date_from, date_to, customer=customer, salesperson=salesperson,
                              item=item, item_category=category)
        for line in lines:
            line['month'] = line['date'].strftime('%b %Y')
        groups = summarise(lines, dimension, period_months(date_from, date_to))
        _, label = DIMENSIONS[dimension]
        net = sum((l['net'] for l in lines), ZERO)
        top = groups[0] if groups and dimension != 'month' else None

        sections = [
            cards_section([
                card('Net Sales', fmt_number(net), color='success', excel_sum='net'),
                card(f'{label}s', fmt_int(sum(1 for g in groups if g['lines'])), color='primary', fmt='int'),
                card('Documents', fmt_int(len({l['id'] for l in lines})), color='info', fmt='int'),
                card(f'Top {label}', top['label'] if top else '—', color='secondary', fmt='text'),
            ]),
            info_section({
                'company': company.company_name,
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'grouped by': label,
                'amounts': 'Base currency, before VAT; credit notes subtract',
            }),
            breakdown_section(
                header=f'Net sales by {label.lower()}',
                rows=groups,
                columns=[column('label', label, width=2.0, excel_width=32),
                         column('documents', 'Documents', 'int', width=0.7),
                         column('quantity', 'Qty', FMT_NUMBER, width=0.8),
                         column('net', 'Net Sales', FMT_MONEY, width=1.0)],
                chart=chart('line' if dimension == 'month' else 'bar', 'label', 'net', title=f'By {label.lower()}'),
                share_column=None if dimension == 'month' else 'net',
                empty_text='No posted sales in this period.'),
            table_section(header='Lines', columns=DETAIL_COLUMNS, rows=lines,
                          totals={'net': 'sum'}, empty_text='No posted sales in this period.'),
        ]
        return {'company': company, 'sub_title': f'By {label.lower()} · {fmt_date(date_from)} – {fmt_date(date_to)}',
                'sections': sections}
