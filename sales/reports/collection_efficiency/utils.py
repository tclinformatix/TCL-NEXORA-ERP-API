"""
Collection Effectiveness — how much of what could have been collected in the period was.

    CEI = (opening receivables + billed − closing receivables)
          ÷ (opening receivables + billed − closing current receivables) × 100

Receivables are the ageing's open items (``ar_open_items.ageing``) the day before the period and at
its end; "current" is the not-yet-due bucket at the end; billed is posted invoices and debit notes
less credit notes, VAT included (``documents.billing_documents``). 100% means everything that fell
due was collected. Beside it: what settled receivables in the period, by how (receipts, advances,
VDS / AIT certificates, credit notes, write-offs) — read from Collections' settlements.
"""
from datetime import timedelta
from decimal import Decimal

from ..base import (
    FMT_MONEY, BaseSalesReport, ZERO,
    breakdown_section, card, cards_section, chart, column, fmt_date, fmt_number, fmt_percent, info_section,
    table_section,
)
from ..base.documents import _m, billing_documents


def cei(opening, billed, closing, closing_current):
    collectible = opening + billed - closing_current
    if collectible <= ZERO:
        return None
    return ((opening + billed - closing) / collectible * 100).quantize(Decimal('0.1'))


def settlements_by_source(company, date_from, date_to, customer=None):
    """Settlements made in the period and still standing, base currency, by source."""
    from sales.receivables.models import ARSettlement, SettlementSource, SettlementStatus
    qs = ARSettlement.objects.filter(company=company, settlement_date__gte=date_from, settlement_date__lte=date_to,
                                     status=SettlementStatus.ACTIVE)
    if customer is not None:
        qs = qs.filter(customer=customer)
    settlements = list(qs)
    rates = {}      # the amount is in the open item's currency: convert at that document's rate
    by_type = {}
    for st in settlements:
        by_type.setdefault(st.target_content_type, set()).add(st.target_object_id)
    for content_type, ids in by_type.items():
        for obj in content_type.model_class().objects.filter(pk__in=ids):
            rates[(content_type.pk, str(obj.pk))] = getattr(obj, 'exchange_rate', None) or Decimal('1')
    totals = {}
    for st in settlements:
        rate = rates.get((st.target_content_type_id, st.target_object_id), Decimal('1'))
        totals[st.source] = totals.get(st.source, ZERO) + _m(st.amount * rate)
    labels = dict(SettlementSource.choices)
    return [{'source': labels.get(k, k), 'amount': v} for k, v in sorted(totals.items(), key=lambda kv: -kv[1])]


def collection_figures(company, date_from, date_to, customer=None):
    from sales.receivables.utils.ar_open_items import ageing
    opening = ageing(company, date_from - timedelta(days=1), customer)['totals']
    closing = ageing(company, date_to, customer)['totals']
    billed = sum((d['total'] for d in billing_documents(company, date_from, date_to, customer=customer)), ZERO)
    figures = {'opening': opening['total_open'], 'billed': billed, 'closing': closing['total_open'],
               'closing_current': closing['buckets']['current']}
    figures['collected'] = figures['opening'] + billed - figures['closing']
    figures['cei'] = cei(figures['opening'], billed, figures['closing'], figures['closing_current'])
    return figures


class CollectionEfficiencyReport(BaseSalesReport):

    REPORT_NAME = 'Collection Effectiveness'
    SHEET_TITLE = 'Collections'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        customer = ctx.resolve_customer(params, company)
        date_from, date_to = ctx.date_range(params, default_days=30)
        f = collection_figures(company, date_from, date_to, customer)
        by_source = settlements_by_source(company, date_from, date_to, customer)
        steps = [
            {'step': f'Open receivables on {fmt_date(date_from - timedelta(days=1))}', 'amount': f['opening']},
            {'step': 'Billed in the period (net of credit notes)', 'amount': f['billed']},
            {'step': f'Open receivables on {fmt_date(date_to)}', 'amount': f['closing']},
            {'step': '  of which not yet due', 'amount': f['closing_current']},
            {'step': 'Collected or otherwise settled', 'amount': f['collected']},
        ]
        sections = [
            cards_section([
                card('Collection Effectiveness', fmt_percent(f['cei']) if f['cei'] is not None else '—',
                     color='primary', fmt='percent'),
                card('Collected / Settled', fmt_number(f['collected']), color='success'),
                card('Billed', fmt_number(f['billed']), color='info'),
                card('Still Open', fmt_number(f['closing']), color='danger'),
            ]),
            info_section({
                'company': company.company_name,
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'customer': customer.customer_name if customer else 'All customers',
                'formula': '(Opening + billed − closing) ÷ (opening + billed − closing not yet due) × 100',
            }),
            table_section(header='How the figure is built',
                          columns=[column('step', 'Step', width=3.0, excel_width=50),
                                   column('amount', 'Amount', FMT_MONEY)],
                          rows=steps, serial=False),
            breakdown_section(
                header='Settled in the period, by how', rows=by_source,
                columns=[column('source', 'Settled By', width=1.6), column('amount', 'Amount', FMT_MONEY)],
                chart=chart('donut', 'source', 'amount', title='Settlements'), share_column='amount',
                empty_text='Nothing was settled in this period.'),
        ]
        return {'company': company, 'sub_title': f'{fmt_date(date_from)} – {fmt_date(date_to)}',
                'sections': sections}

