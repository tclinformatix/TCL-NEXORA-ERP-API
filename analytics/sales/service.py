"""
The Sales tab: what was sold, what is still to deliver and bill, and what customers owe.

Every figure is one the sales reports already produce, read through the same functions so the
tab and the report behind each widget cannot disagree:

  * net sales, billed       -- ``sales.reports.base.documents.billing_documents`` (Sales Register)
  * revenue trend           -- ``sales.revenue.utils.revenue_ledger`` (the GL, so IPC revenue too)
  * backlog                 -- ``sales.reports.open_orders.utils.backlog_rows`` (Open Orders)
  * delivered not invoiced  -- ``accrual_service.delivered_not_invoiced`` (DNI)
  * receivables, ageing     -- ``ar_open_items.ageing`` (AR Ageing)
  * DSO                     -- ``sales.reports.dso.utils.dso_figures`` (DSO)

## One company at a time

Receivables and revenue are in a company's base currency and on its ledger; two companies cannot
be added. A caller holding several companies who has not chosen one gets ``needs_company`` back,
the finance tab's rule (``analytics.finance.base``).

Amounts are decimal strings (``analytics.core.money``).
"""
from collections import OrderedDict
from datetime import timedelta

from django.utils import timezone

from analytics.core import cache as analytics_cache
from analytics.core.cache import DOMAIN_LEDGER, DOMAIN_SALES, TTL_SERIES, TTL_TODAY
from analytics.core.money import ZERO, money
from analytics.core.provider import AIMetric, AnalyticsProvider, register

SERVICE = 'erp'
FEATURE = 'sales-reports'
TOP_N = 8
DOMAINS = (DOMAIN_SALES, DOMAIN_LEDGER)

# Revenue ledger sources folded into the trend's three series.
SALES_SOURCES = {'SALES_INVOICE', 'SALES_CREDIT_NOTE', 'SALES_DEBIT_NOTE', 'DEFERRED_REVENUE', 'REVENUE_ACCRUAL'}
CONSTRUCTION_SOURCES = {'IPC', 'RA_BILL', 'REVENUE_RECOGNITION'}


def _series_of(source):
    if source in SALES_SOURCES:
        return 'sales'
    if source in CONSTRUCTION_SOURCES:
        return 'construction'
    return 'other'


class SalesBase(AnalyticsProvider):
    """Scope, window and envelope -- the procurement tab's ``run``/``_envelope`` shape."""

    requires = ((FEATURE, 'view'),)
    cache_domains = DOMAINS

    def run(self):
        cacheable = self.cache_ttl is not None
        key = self.cache_key() if cacheable else None
        if cacheable and not self.context.refresh:
            cached = analytics_cache.get(key)
            if cached is not None:
                return {**cached, 'cache': 'hit'}
        payload = self.build()
        if cacheable:
            analytics_cache.set(key, payload, self.cache_ttl)
        return {**payload, 'cache': 'miss'}

    def _envelope(self, data):
        return {'service': SERVICE, 'generated_at': timezone.now().isoformat(), 'is_stale': False, 'data': data}

    def company(self):
        """The one company the figures are for, or a guard payload explaining why there is none."""
        from snapshot.models import CompanyModelSnapShot
        if not self.context.company_ids:
            return None, {'needs_company': False, 'has_scope': False,
                          'reason': 'No company is in your scope, so there are no sales to show.'}
        if self.context.needs_company:
            return None, {'needs_company': True, 'has_scope': True,
                          'company_count': len(self.context.company_ids),
                          'reason': 'Sales are in each company\'s own currency and ledger. Choose a company.'}
        company = CompanyModelSnapShot.objects.filter(pk=self.context.scoped_company_ids[0]).first()
        if company is None:
            return None, {'needs_company': False, 'has_scope': False, 'reason': 'The company was not found.'}
        return company, None

    def window(self):
        return self.context.resolved_range(today=self.context.as_of or timezone.localdate())

    def guarded(self, compute):
        company, guard = self.company()
        if guard is not None:
            return self._envelope(guard)
        start, end = self.window()
        return self._envelope({'needs_company': False, 'has_scope': True, 'date_from': start.isoformat(),
                               'date_to': end.isoformat(), **compute(company, start, end)})


@register
class SalesSummary(SalesBase):
    key = 'sales.summary'
    cache_ttl = TTL_TODAY

    ai_summary = ('Sales for the period -- net sales, credit notes, billed incl. VAT -- with the open order '
                  'backlog, goods delivered but not invoiced, receivables (open, overdue, credits) and DSO.')
    ai_metrics = (
        AIMetric('net_sales', unit='currency'), AIMetric('credited', unit='currency'),
        AIMetric('billed', unit='currency'), AIMetric('backlog_value', unit='currency'),
        AIMetric('open_orders', unit='count'), AIMetric('dni_value', unit='currency'),
        AIMetric('receivable_open', unit='currency'), AIMetric('receivable_overdue', unit='currency'),
        AIMetric('dso_days', unit='days'),
    )

    def build(self):
        return self.guarded(self._summary)

    @staticmethod
    def _summary(company, start, end):
        from sales.receivables.utils.ar_open_items import ageing
        from sales.reports.base.documents import billing_documents
        from sales.reports.dso.utils import dso_figures
        from sales.reports.open_orders.utils import backlog_rows
        from sales.revenue.utils.accrual_service import delivered_not_invoiced
        docs = billing_documents(company, start, end)
        backlog = backlog_rows(company)
        aged = ageing(company)['totals']
        overall, _ = dso_figures(company, start, end)
        return {
            'net_sales': money(sum((d['net'] for d in docs), ZERO)),
            'credited': money(-sum((d['net'] for d in docs if d['sign'] < 0), ZERO)),
            'billed': money(sum((d['total'] for d in docs), ZERO)),
            'invoices': sum(1 for d in docs if d['kind'] == 'invoice'),
            'backlog_value': money(sum((r['open_value'] for r in backlog), ZERO)),
            'open_orders': len({r['order_id'] for r in backlog}),
            'late_lines': sum(1 for r in backlog if r['days_late'] > 0),
            'dni_value': money(sum((r['amount'] for r in delivered_not_invoiced(company)), ZERO)),
            'receivable_open': money(aged['total_open']),
            'receivable_overdue': money(aged['overdue']),
            'unapplied_credits': money(aged['credits']),
            'dso_days': str(overall['dso']) if overall['dso'] is not None else None,
        }


@register
class SalesSeries(SalesBase):
    key = 'sales.series'
    cache_ttl = TTL_SERIES

    ai_summary = ('Revenue per month off the general ledger, oldest first, split into sales documents, '
                  'construction billing (IPC / RA bill / recognition) and other journals.')

    def build(self):
        return self.guarded(self._series)

    @staticmethod
    def _series(company, start, end):
        from sales.revenue.utils.revenue_ledger import query
        # Every month of the window, empty ones as zero, so the trend's axis is continuous.
        buckets, cursor = OrderedDict(), start.replace(day=1)
        while cursor <= end:
            month = cursor.isoformat()
            buckets[month] = {'month': month, 'sales': ZERO, 'construction': ZERO, 'other': ZERO}
            cursor = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
        for row in query(company, start, end):
            month = row['date'].replace(day=1).isoformat()
            bucket = buckets.setdefault(month, {'month': month, 'sales': ZERO, 'construction': ZERO, 'other': ZERO})
            bucket[_series_of(row['source'])] += row['amount']
        rows = []
        for month in sorted(buckets):
            b = buckets[month]
            rows.append({'month': month, 'sales': money(b['sales']), 'construction': money(b['construction']),
                         'other': money(b['other']), 'total': money(b['sales'] + b['construction'] + b['other'])})
        return {'buckets': rows, 'basis': 'Posted revenue on the general ledger, by voucher date.'}


@register
class SalesTopCustomers(SalesBase):
    key = 'sales.customers'
    cache_ttl = TTL_SERIES

    ai_summary = ('The customers with the most net sales in the period, with what each still owes and how '
                  'much of it is overdue.')
    ai_list_field = 'customers'

    def build(self):
        return self.guarded(self._customers)

    @staticmethod
    def _customers(company, start, end):
        from sales.receivables.utils.ar_open_items import ageing
        from sales.reports.base.documents import billing_documents
        totals = OrderedDict()
        for doc in billing_documents(company, start, end):
            row = totals.setdefault(doc['customer_id'], {'customer_id': doc['customer_id'],
                                                         'customer_name': doc['customer_name'], 'net': ZERO})
            row['net'] += doc['net']
        owed = {r['customer_id']: r for r in ageing(company)['customers']}
        ranked = sorted(totals.values(), key=lambda r: -r['net'])
        grand = sum((r['net'] for r in ranked), ZERO)
        return {
            'customers': [{
                'customer_id': r['customer_id'], 'customer_name': r['customer_name'], 'net_sales': money(r['net']),
                'share': str((r['net'] / grand * 100).quantize(ZERO)) if grand else None,
                'open': money(owed.get(r['customer_id'], {}).get('total_open')),
                'overdue': money(owed.get(r['customer_id'], {}).get('overdue')),
            } for r in ranked[:TOP_N]],
            'customer_count': len(ranked),
            'net_sales': money(grand),
        }


@register
class SalesAgeing(SalesBase):
    key = 'sales.ageing'
    cache_ttl = TTL_TODAY

    ai_summary = ('Customer receivables today by days past due (current, 1-30, 31-60, 61-90, 91-180, over 180), '
                  'with the most overdue customers.')
    ai_metrics = (AIMetric('total_open', unit='currency'), AIMetric('overdue', unit='currency'))
    ai_list_field = 'buckets'

    def build(self):
        return self.guarded(self._ageing)

    @staticmethod
    def _ageing(company, start, end):
        from sales.receivables.utils.ar_open_items import ageing
        data = ageing(company)
        totals = data['totals']
        return {
            'as_of': data['as_of'].isoformat(),
            'buckets': [{'key': b['key'], 'label': b['label'], 'amount': money(totals['buckets'][b['key']])}
                        for b in data['buckets']],
            'total_open': money(totals['total_open']), 'overdue': money(totals['overdue']),
            'credits': money(totals['credits']), 'net': money(totals['net']),
            'overdue_customers': [{
                'customer_id': r['customer_id'], 'customer_name': r['customer_name'], 'overdue': money(r['overdue']),
                'oldest_overdue_days': r['oldest_overdue_days'],
            } for r in data['customers'] if r['overdue'] > 0][:TOP_N],
        }
