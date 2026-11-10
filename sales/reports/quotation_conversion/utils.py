"""
Quotation Conversion — how many quotations dated in the period became orders, how many were lost
and why, and the win rate by customer and salesperson.

A quotation superseded by a revision (REVISED) is counted once, through its latest revision, so a
quote revised three times is still one quote. Win rate = won ÷ decided, where won is ordered or
partially ordered and decided adds lost; quotations still open are not in the denominator.
Values are the quotations' totals before VAT in base currency; "ordered value" is the net value of
the live sales orders raised from them (the orders that count towards its status).
"""
from collections import OrderedDict
from decimal import Decimal

from django.db.models import Sum

from ..base import (
    FMT_DATE, FMT_MONEY, FMT_PERCENT, BaseSalesReport, ZERO,
    breakdown_section, card, cards_section, column, fmt_date, fmt_int, fmt_number, fmt_percent, info_section,
    table_section,
)
from ..base.documents import _m

WON = ('CONVERTED', 'PARTIALLY_CONVERTED')
LOST = ('LOST',)
OPEN = ('DRAFT', 'PENDING_APPROVAL', 'APPROVED', 'REJECTED')

COLUMNS = [
    column('date', 'Date', FMT_DATE, width=0.8),
    column('number', 'Quotation', width=1.1, excel_width=20),
    column('revision', 'Rev', 'int', width=0.4),
    column('customer_name', 'Customer', width=1.7, excel_width=30),
    column('salesperson', 'Salesperson', width=1.1, excel_width=20),
    column('status', 'Status', width=0.9, excel_width=16),
    column('lost_reason', 'Lost Reason', width=1.1, excel_width=22),
    column('value', 'Quoted Value', FMT_MONEY, width=1.0),
    column('ordered_value', 'Ordered Value', FMT_MONEY, width=1.0),
]


def _pct(part, whole):
    return (Decimal(part) / Decimal(whole) * 100).quantize(Decimal('0.1')) if whole else ZERO


def quotation_rows(company, date_from, date_to, customer=None, salesperson=None):
    from django.db.models import Q
    from sales.quotation.models import Quotation, QuotationStatus
    from sales.sales_order.models import SalesOrder
    from sales.sales_order.utils.sales_order_service import LIVE_FOR_LINKS
    qs = (Quotation.objects.filter(company=company, document_date__gte=date_from, document_date__lte=date_to)
          .exclude(status__in=(QuotationStatus.REVISED, QuotationStatus.CANCELLED))
          .select_related('customer__salesperson', 'salesperson'))
    if customer is not None:
        qs = qs.filter(customer=customer)
    if salesperson is not None:
        qs = qs.filter(Q(salesperson=salesperson) | Q(salesperson__isnull=True, customer__salesperson=salesperson))
    quotes = list(qs.order_by('document_date', 'quotation_no'))
    ordered = {r['quotation_id']: r['v'] for r in SalesOrder.objects.filter(quotation__in=quotes)
               .filter(status__in=LIVE_FOR_LINKS).values('quotation_id').annotate(v=Sum('net_amount'))}
    rows = []
    for q in quotes:
        rate = q.exchange_rate or Decimal('1')
        person = q.salesperson or q.customer.salesperson
        rows.append({
            'id': str(q.pk), 'date': q.document_date, 'number': q.quotation_no, 'revision': q.revision,
            'customer_name': q.customer.customer_name,
            'salesperson': getattr(person, 'employee_full_name', '') or 'Unassigned',
            'status_code': q.status, 'status': q.get_status_display(),
            'lost_reason': q.get_lost_reason_display() if q.lost_reason else '',
            'value': _m(q.net_amount * rate), 'ordered_value': _m((ordered.get(q.pk) or ZERO) * rate),
        })
    return rows


def conversion_summary(rows, key):
    groups = OrderedDict()
    for row in rows:
        g = groups.setdefault(row[key], {'label': row[key], 'quoted': 0, 'won': 0, 'lost': 0, 'open': 0,
                                         'value': ZERO, 'won_value': ZERO})
        g['quoted'] += 1
        g['value'] += row['value']
        if row['status_code'] in WON:
            g['won'] += 1
            g['won_value'] += row['ordered_value']
        elif row['status_code'] in LOST:
            g['lost'] += 1
        else:
            g['open'] += 1
    for g in groups.values():
        g['win_rate'] = _pct(g['won'], g['won'] + g['lost'])
    return sorted(groups.values(), key=lambda g: -g['value'])


SUMMARY_COLUMNS = [
    column('label', '', width=1.8), column('quoted', 'Quoted', 'int', width=0.6),
    column('won', 'Won', 'int', width=0.5), column('lost', 'Lost', 'int', width=0.5),
    column('open', 'Open', 'int', width=0.5), column('win_rate', 'Win Rate', FMT_PERCENT, width=0.7),
    column('value', 'Quoted Value', FMT_MONEY), column('won_value', 'Ordered Value', FMT_MONEY),
]


class QuotationConversionReport(BaseSalesReport):

    REPORT_NAME = 'Quotation Conversion'
    SHEET_TITLE = 'Quotations'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        customer = ctx.resolve_customer(params, company)
        salesperson = ctx.resolve_salesperson(params, company)
        date_from, date_to = ctx.date_range(params, default_days=90)
        rows = quotation_rows(company, date_from, date_to, customer, salesperson)

        won = sum(1 for r in rows if r['status_code'] in WON)
        lost = sum(1 for r in rows if r['status_code'] in LOST)
        reasons = OrderedDict()
        for row in rows:
            if row['status_code'] in LOST:
                g = reasons.setdefault(row['lost_reason'] or 'Not given',
                                       {'reason': row['lost_reason'] or 'Not given', 'count': 0, 'value': ZERO})
                g['count'] += 1
                g['value'] += row['value']

        def summary(label, key):
            cols = [column('label', label, width=1.8)] + SUMMARY_COLUMNS[1:]
            return breakdown_section(header=f'Conversion by {label.lower()}', rows=conversion_summary(rows, key),
                                     columns=cols, empty_text='No quotations in this period.')

        sections = [
            cards_section([
                card('Quotations', fmt_int(len(rows)), color='primary', fmt='int'),
                card('Won', fmt_int(won), color='success', fmt='int'),
                card('Lost', fmt_int(lost), color='danger', fmt='int'),
                card('Win Rate', fmt_percent(_pct(won, won + lost)), color='info', fmt='percent'),
                card('Ordered Value', fmt_number(sum((r['ordered_value'] for r in rows), ZERO)), color='secondary',
                     excel_sum='ordered_value'),
            ]),
            info_section({
                'company': company.company_name,
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'win rate': 'Won ÷ (won + lost); open quotations are not counted',
                'revisions': 'Counted once, through the latest revision',
            }),
            summary('Salesperson', 'salesperson'),
            summary('Customer', 'customer_name'),
            breakdown_section(
                header='Why quotations were lost', rows=sorted(reasons.values(), key=lambda g: -g['count']),
                columns=[column('reason', 'Reason', width=1.8), column('count', 'Quotations', 'int', width=0.7),
                         column('value', 'Quoted Value', FMT_MONEY)],
                empty_text='No quotations lost in this period.'),
            table_section(header='Quotations', columns=COLUMNS, rows=rows,
                          totals={'value': 'sum', 'ordered_value': 'sum'},
                          empty_text='No quotations in this period.'),
        ]
        return {'company': company, 'sub_title': f'{fmt_date(date_from)} – {fmt_date(date_to)}',
                'sections': sections}
