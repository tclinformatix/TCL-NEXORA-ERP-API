"""
What the company owes its suppliers, and how long it has owed it.

## The report is reused, not reimplemented

`PayablesReportUtils.ap_aging` already owns three rules that a fresh
implementation gets subtly wrong, and getting any of them wrong produces a
number that disagrees with the payables report printed from the same data:

* open amount is `total_payable_base - (settled_amount + credited_amount +
  advance_adjusted_amount) x exchange_rate` (see `bill_open_base`), on POSTED bills that
  are not `FULLY_PAID` -- not the bill total, and not the unpaid invoice count;
* GR-IR (goods received, not yet invoiced) is a SECOND block with its own
  ageing, from `PurchasePayableRecord`, and is not part of invoiced AP;
* both are aged from a document date, and the bucket edges are the report's.

So this provider calls that method and reshapes its answer for the wire. It
does not re-derive any of it.

## The ageing is by INVOICE date, not due date

`ap_aging` ages a bill from `supplier_invoice_date`. That is not the same
question as "how overdue is this", and on suppliers with 60-day terms the two
answers differ by two whole buckets. The distinction is stated on the payload
rather than corrected here: correcting it would mean this widget and the
payables report disagreed, which is worse than one honest caveat.

## Amounts come back as raw Decimals

`ap_aging` is a report utility and returns `Decimal` throughout. Every amount
crossing this boundary is stringified -- see `analytics.core.money`.
"""
from procurement.reports.payables.utils import AGING_BUCKETS, PayablesReportUtils

from analytics.core.cache import DOMAIN_PAYABLES, TTL_SERIES
from analytics.core.money import ZERO, money, ratio, to_decimal
from analytics.core.provider import AIMetric, register

from .base import TOP_N, FinanceProvider

#: Wire key -> what a reader should see. The report's own keys are terse
#: (`1_30`), and translating them in the frontend would put the vocabulary in
#: two places.
BUCKET_LABELS = {
    'current': 'Not yet due',
    '1_30': '1-30 days',
    '31_60': '31-60 days',
    '61_90': '61-90 days',
    '90_plus': 'Over 90 days',
}

#: The bucket that matters. Anything here has been outstanding for a quarter.
OVERDUE_BUCKET = '90_plus'


class ScopedPayables(PayablesReportUtils):
    """
    `PayablesReportUtils` with the company handed to it rather than sniffed.

    The base class resolves its company through
    `UserAccessServiceUtils.get_scoped_company()`, which reads `?company_id=`
    off the request and validates it -- the same company this dashboard already
    resolved and guarded. Re-resolving it would work, and would also mean this
    widget answered for a different company than the rest of the page whenever
    the two disagreed. Overriding `_company` makes the coupling explicit and
    lets a test construct the utility without a request at all.
    """

    def __init__(self, request, company):
        super().__init__(request)
        self._scoped_company = company

    def _company(self):
        return self._scoped_company


# Public since the procurement tab's supplier payables read through it too.
_ScopedPayables = ScopedPayables


@register
class ApAgeingProvider(FinanceProvider):
    """`finance.ap_ageing` -- invoiced AP and GR-IR, bucketed by age."""

    key = 'finance.ap_ageing'
    widget = 'finance.ap_ageing'
    cache_domains = (DOMAIN_PAYABLES,)
    cache_ttl = TTL_SERIES

    ai_summary = (
        'What the company owes suppliers, bucketed by age: invoiced accounts '
        'payable and goods received but not yet invoiced (GR-IR), aged from '
        'the supplier invoice date, not the due date.'
    )
    ai_metrics = (
        AIMetric('ap_total', unit='amount', definition_key='finance.ap_ageing.ap_total'),
        AIMetric('ap_overdue_90', unit='amount'),
        AIMetric('gr_ir_total', unit='amount', definition_key='finance.ap_ageing.gr_ir_total'),
        AIMetric('gr_ir_overdue_90', unit='amount'),
        AIMetric('grand_total', unit='amount'),
        AIMetric('supplier_count', unit='count'),
    )
    ai_list_field = 'suppliers'

    def build(self):
        refusal = self.guard(available=False, ap=None, gr_ir=None, suppliers=[])
        if refusal is not None:
            return refusal

        company = self._company()
        if company is None:
            return self.unavailable(
                'This company has no ERP record, so its vendor bills cannot be read.',
                ap=None, gr_ir=None, suppliers=[],
            )

        as_of = self.context.as_of
        report = _ScopedPayables(self.context.request, company).ap_aging(as_of=as_of)

        totals = report['totals']
        ap_total = to_decimal(totals['invoiced_ap_total'])
        gr_ir_total = to_decimal(totals['gr_ir_total'])

        return self.ok(
            available=True,
            as_of=report['as_of'],
            buckets=[key for key, _ in AGING_BUCKETS],
            ap={
                'total': money(ap_total),
                'by_bucket': self._buckets(totals['invoiced_ap'], ap_total),
                'overdue_90': money(totals['invoiced_ap'].get(OVERDUE_BUCKET, ZERO)),
            },
            gr_ir={
                'total': money(gr_ir_total),
                'by_bucket': self._buckets(totals['gr_ir'], gr_ir_total),
                'overdue_90': money(totals['gr_ir'].get(OVERDUE_BUCKET, ZERO)),
                'note': (
                    'Goods received and not yet invoiced. This sits in the GR-IR '
                    'clearing account, not in accounts payable, and it clears '
                    'when the supplier bills for it.'
                ),
            },
            grand_total=money(totals['grand_total']),
            suppliers=self._suppliers(report['rows']),
            supplier_count=len(report['rows']),
            ageing_basis=(
                'Aged from the supplier invoice date, not the payment due date -- '
                'the same rule the payables report uses. A supplier on 60-day '
                'terms will therefore show in the 31-60 bucket while still '
                'within terms.'
            ),
            basis=(
                'Posted vendor bills that are not fully paid, at '
                'total payable less settled. GR-IR is a separate block from '
                'goods-receipt records, excluding reversed ones.'
            ),
        )

    # ------------------------------------------------------------------

    def _company(self):
        from snapshot.models import CompanyModelSnapShot

        return CompanyModelSnapShot.objects.filter(pk=self.company_id).first()

    def _buckets(self, amounts, total):
        """The report's bucket dict as ordered, labelled, stringified rows."""
        return [{
            'key': key,
            'label': BUCKET_LABELS.get(key, key),
            'value': money(amounts.get(key, ZERO)),
            'share': ratio(amounts.get(key, ZERO), total),
        } for key, _ in AGING_BUCKETS]

    def _suppliers(self, rows):
        """
        The largest exposures, invoiced and GR-IR together.

        Ranked on the two combined rather than on AP alone: a supplier who has
        delivered a great deal and invoiced none of it is exactly as much of a
        commitment, and ranking on AP would put them last.
        """
        ranked = []
        for row in rows:
            ap_total = to_decimal(row['invoiced_ap_total'])
            gr_ir_total = to_decimal(row['gr_ir_total'])
            combined = ap_total + gr_ir_total
            if combined <= ZERO:
                continue
            ranked.append({
                'key': row['supplier_id'],
                'label': row['supplier_name'] or 'Unnamed supplier',
                'value': money(combined),
                'ap': money(ap_total),
                'gr_ir': money(gr_ir_total),
                'overdue_90': money(row['invoiced_ap'].get(OVERDUE_BUCKET, ZERO)),
            })
        ranked.sort(key=lambda entry: -to_decimal(entry['value']))
        return ranked[:TOP_N]
