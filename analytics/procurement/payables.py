"""
What each supplier is owed, and which bills are still on their way to being owed.

## The ageing is the report's, not a copy of it

`PayablesReportUtils.ap_aging` is what `vendor-outstanding` prints and what the
finance tab's `finance.ap_ageing` reshapes. This calls it through the same
`ScopedPayables` wrapper the finance provider uses, so the three cannot
disagree. See `analytics/finance/payables.py` for the rules it owns and the
invoice-date (not due-date) caveat, which travels with the payload.

It is served here, under `procurement-reports`, because that is the grant the
`vendor-outstanding` report already carries. A buyer who can print the report
should not need `accounting-reports` to see the same figures on their own page.

## The bill pipeline is one aggregate

Posted bills are the liability; drafts and bills awaiting approval are what is
about to become one. They are counted in one query with filtered aggregates, so
the page can say "3 bills worth 1.2m are waiting on a signature" without a
second round trip.
"""

from decimal import Decimal

from django.db.models import Count, Min, Q

from procurement.reports.payables.utils import AGING_BUCKETS
from procurement.vendor_bill.models import BillStatus, MatchStatus, VendorBill

from analytics.core.cache import DOMAIN_PAYABLES, DOMAIN_PROCUREMENT, TTL_SERIES
from analytics.core.money import ZERO as MONEY_ZERO, ratio, to_decimal
from analytics.core.provider import AIMetric, register
from analytics.finance.payables import BUCKET_LABELS, OVERDUE_BUCKET, ScopedPayables

from .base import ProcurementBase, days_since, money, total

#: Suppliers returned. The full list is the vendor-outstanding report.
SUPPLIER_ROWS = 10

FEATURE = 'procurement-reports'


@register
class SupplierPayables(ProcurementBase):

    key = 'procurement.payables'
    requires = ((FEATURE, 'view'),)
    cache_domains = (DOMAIN_PROCUREMENT, DOMAIN_PAYABLES)
    cache_ttl = TTL_SERIES

    ai_summary = (
        'What is owed to each supplier -- invoiced and GR-IR combined, aged '
        'from the invoice date -- largest exposure first, for one company.'
    )
    ai_metrics = (
        AIMetric('ap_total', unit='currency'),
        AIMetric('ap_overdue_90', unit='currency'),
        AIMetric('gr_ir_total', unit='currency'),
        AIMetric('grand_total', unit='currency'),
        AIMetric('supplier_count', unit='count'),
    )
    ai_list_field = 'suppliers'

    def _company(self):
        """
        One company, or `None` when the caller must choose.

        An ageing belongs to one company's books. A single-company grant needs
        no selection; anything wider does.
        """
        from snapshot.models import CompanyModelSnapShot

        company_id = self.context.company_id
        if company_id is None:
            grant = self.company_ids()
            if len(grant) != 1:
                return None
            company_id = grant[0]
        return CompanyModelSnapShot.objects.filter(pk=company_id).first()

    def build(self):
        if not self.company_ids():
            return self._envelope({'has_scope': False, 'suppliers': []})

        company = self._company()
        if company is None:
            return self._envelope({'has_scope': True, 'needs_company': True, 'suppliers': []})

        report = ScopedPayables(self.context.request, company).ap_aging(as_of=self.context.as_of)
        totals = report['totals']
        ap_total = to_decimal(totals['invoiced_ap_total'])

        return self._envelope({
            'has_scope': True,
            'as_of': str(report['as_of']),
            'ap': {
                'total': money(ap_total),
                'overdue_90': money(totals['invoiced_ap'].get(OVERDUE_BUCKET, MONEY_ZERO)),
                'by_bucket': [{
                    'key': key,
                    'label': BUCKET_LABELS.get(key, key),
                    'value': money(totals['invoiced_ap'].get(key, MONEY_ZERO)),
                    'share': ratio(totals['invoiced_ap'].get(key, MONEY_ZERO), ap_total),
                } for key, _ in AGING_BUCKETS],
            },
            'gr_ir_total': money(totals['gr_ir_total']),
            'grand_total': money(totals['grand_total']),
            'supplier_count': len(report['rows']),
            'suppliers': self._suppliers(report['rows']),
            'bills': self._bill_pipeline(company),
            'ageing_basis': (
                'Aged from the supplier invoice date, not the payment due date -- '
                'the same rule as the vendor-outstanding report.'
            ),
        })

    def _suppliers(self, rows):
        """Largest combined exposure first -- invoiced and GR-IR together."""
        ranked = []
        for row in rows:
            ap = to_decimal(row['invoiced_ap_total'])
            gr_ir = to_decimal(row['gr_ir_total'])
            if ap + gr_ir <= 0:
                continue
            ranked.append({
                'id': row['supplier_id'],
                'label': row['supplier_name'] or 'Unnamed supplier',
                'ap': money(ap),
                'gr_ir': money(gr_ir),
                'total': money(ap + gr_ir),
                'overdue_90': money(row['invoiced_ap'].get(OVERDUE_BUCKET, MONEY_ZERO)),
            })
        ranked.sort(key=lambda entry: -Decimal(entry['total']))
        return ranked[:SUPPLIER_ROWS]

    def _bill_pipeline(self, company):
        bills = VendorBill.objects.filter(company=company)
        pending = Q(status=BillStatus.PENDING_APPROVAL)
        draft = Q(status=BillStatus.DRAFT)
        mismatch = Q(status__in=(BillStatus.DRAFT, BillStatus.PENDING_APPROVAL),
                     match_status__in=(MatchStatus.VARIANCE, MatchStatus.EXCEPTION))
        figures = bills.aggregate(
            pending_count=Count('id', filter=pending),
            pending_value=total('total_payable_base', filter=pending),
            pending_oldest=Min('created_at', filter=pending),
            draft_count=Count('id', filter=draft),
            draft_value=total('total_payable_base', filter=draft),
            mismatch_count=Count('id', filter=mismatch),
        )
        return {
            'pending_approval': {
                'count': figures['pending_count'],
                'value': money(figures['pending_value']),
                'oldest_days': days_since(figures['pending_oldest'], self.today()),
            },
            'draft': {'count': figures['draft_count'], 'value': money(figures['draft_value'])},
            'match_issues': figures['mismatch_count'],
        }
