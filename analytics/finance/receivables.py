"""
Who owes the company money, read off the AR control account.

## There is no debtor ageing here, and there cannot be

Ageing a receivable needs a document with a due date per open item. This
system has no customer master and no sales invoice: `SubsidiaryEntityType`
declares `CUSTOMER`, but the only place a customer appears is as a tag on a
journal line. Payables ageing exists precisely because vendor bills DO carry
those dates.

So this answers a different, answerable question -- how the AR control balance
splits by party -- and says plainly that it is not an ageing. What it can offer
instead is **posting age**: how long ago the oldest entry for that party landed
on the control account. That is a genuine signal (a party whose oldest posting
is 400 days old and whose balance never moves is worth a call) and it is
labelled as what it is, never as "days overdue".

## An untagged balance is reported, not hidden

`JournalLine.subsidiary_entity` is nullable, and on a real ledger a good deal
of the AR control balance carries no party at all. Dropping those lines would
produce a party breakdown whose total quietly disagreed with the control
account -- the classic breakdown-that-does-not-add-up. They get their own row.
"""
from django.db.models import Max, Min, Sum

from accounting.reports.base.gl import AccountTree

from analytics.core.cache import DOMAIN_CONFIG, DOMAIN_LEDGER, TTL_SERIES
from analytics.core.money import ZERO, money, present, ratio, to_decimal
from analytics.core.provider import AIMetric, register

from .base import TOP_N, FinanceProvider

UNTAGGED_KEY = '__untagged__'


@register
class ArByPartyProvider(FinanceProvider):
    """`finance.ar_by_party` -- the AR control balance, split by subsidiary entity."""

    key = 'finance.ar_by_party'
    widget = 'finance.ar_by_party'
    cache_domains = (DOMAIN_LEDGER, DOMAIN_CONFIG)
    cache_ttl = TTL_SERIES

    ai_summary = (
        'The accounts-receivable control balance split by party -- not an '
        'ageing (this system has no sales invoice to age), but how long ago '
        'each party\'s oldest posting landed on the control account.'
    )
    ai_metrics = (
        AIMetric('total', unit='amount'),
        AIMetric('party_count', unit='count'),
        AIMetric('account_count', unit='count'),
        AIMetric('ageing_available', unit='boolean'),
    )
    ai_list_field = 'rows'

    def build(self):
        refusal = self.guard(available=False, rows=[], total=None)
        if refusal is not None:
            return refusal

        account_ids = self._control_accounts()
        if not account_ids:
            return self.unavailable(
                'No AR control account is configured for this company, so the '
                'ledger has no account to read receivables from. Set '
                'TreasuryAccountingConfig.default_ar_control to enable this.',
                rows=[], total=None,
                ageing_available=False,
                ageing_reason=self.AGEING_REASON,
            )

        as_of = self.context.as_of
        rows, total = split_by_party(self.gl(), account_ids, as_of)

        return self.ok(
            available=True,
            as_of=as_of.isoformat() if as_of else None,
            by='party',
            total=money(total),
            rows=rows[:TOP_N],
            party_count=len([row for row in rows if row['key'] != UNTAGGED_KEY]),
            account_count=len(account_ids),
            # Not an ageing, and the frontend prints this next to the column.
            ageing_available=False,
            ageing_reason=self.AGEING_REASON,
            document_ageing=self._document_ageing(as_of),
            posting_age_note=(
                'Posting age is how long ago the OLDEST entry for that party '
                'landed on the control account. It is not an invoice age and not '
                'a days-overdue figure -- an old posting with a settled balance '
                'is not a debt.'
            ),
            basis=self.basis,
        )

    def _document_ageing(self, as_of):
        """
        The true debtor ageing, where sales invoices exist: open invoices, debit notes and IPCs by
        days overdue (``sales.receivables``). Additional to the GL split above, which still covers
        receivables raised outside Sales.
        """
        from django.core.exceptions import ValidationError
        from sales.receivables.utils.ar_open_items import ageing
        from snapshot.models import CompanyModelSnapShot
        company = CompanyModelSnapShot.objects.filter(pk=self.company_id).first()
        if company is None:
            return {'available': False}
        try:
            data = ageing(company, as_of)
        except ValidationError as exc:     # an unconfigured company must not break the tile
            return {'available': False, 'reason': ' '.join(exc.messages)}
        totals = data['totals']
        return {
            'available': True,
            'as_of': data['as_of'].isoformat(),
            'buckets': [{'key': b['key'], 'label': b['label'], 'amount': money(totals['buckets'][b['key']])}
                        for b in data['buckets']],
            'total_open': money(totals['total_open']),
            'overdue': money(totals['overdue']),
            'credits': money(totals['credits']),
            'customer_count': len(data['customers']),
        }

    AGEING_REASON = (
        'Debtor ageing needs an invoice with a due date per open item. This '
        'system records no customer and no sales invoice, so ageing cannot be '
        'derived from any source. Payables ageing exists because vendor bills '
        'do carry those dates.'
    )

    # ------------------------------------------------------------------

    def _control_accounts(self):
        """
        The configured AR control account and everything beneath it.

        The subtree, not the single account: a chart that breaks receivables
        into "Trade debtors" and "Retention receivable" under one control head
        posts to the children, and reading only the parent would report zero on
        a company that is owed a great deal.
        """
        from accounting.bank_management.models import TreasuryAccountingConfig

        root_ids = list(TreasuryAccountingConfig.objects.filter(
            company_id=self.company_id, default_ar_control__isnull=False,
        ).values_list('default_ar_control_id', flat=True))
        if not root_ids:
            return []

        tree = AccountTree(self.company_id, {})
        found = set()
        for root_id in root_ids:
            if root_id in tree.by_id:
                found |= tree.descendants_of(root_id)
            else:
                # Configured to an account outside this chart scope. Still read
                # it -- a wrong-scope config is a setup problem, not a reason to
                # report nothing.
                found.add(root_id)
        return list(found)


def split_by_party(gl, account_ids, as_of, *, entity_type=None, credit_positive=False):
    """
    A set of accounts' balance split by party: one grouped query, plus the
    untagged row. Returns `(rows, total)`, largest first.

    Lifted out of `ArByPartyProvider` when `finance.party_balances` needed the
    same split over the payables control account. `account_ids=None` reads
    every account `gl` is scoped to; `entity_type` keeps only lines tagged to
    that kind of party, which leaves no untagged row to report.

    `credit_positive` states every figure as what is OWED TO the party
    (`credit - debit`) whatever the account's nature. It is for a split that
    crosses account types -- an employee holding both an advance and a payable
    -- where the per-account presentation sign would add a debt to its opposite.
    """
    queryset = gl.base_lines()
    if account_ids is not None:
        queryset = queryset.filter(account_id__in=list(account_ids))
    if entity_type is not None:
        queryset = queryset.filter(subsidiary_entity__entity_type=entity_type)
    if as_of is not None:
        queryset = queryset.filter(entry__date__lte=as_of)

    grouped = queryset.values(
        'subsidiary_entity_id',
        'subsidiary_entity__display_name',
        'subsidiary_entity__code',
        'subsidiary_entity__entity_type',
        'account__account_type',
    ).annotate(
        debit=Sum('debit'), credit=Sum('credit'),
        oldest=Min('entry__date'), newest=Max('entry__date'),
    )

    # A party can hold lines on control accounts of more than one type in a
    # chart that splits current and non-current receivables, so the
    # presentation sign is resolved per row and then summed per party.
    merged = {}
    total = ZERO
    for row in grouped:
        signed = to_decimal(row['debit']) - to_decimal(row['credit'])
        shown = -signed if credit_positive else present(
            row['account__account_type'], signed)
        total += shown

        entity_id = row['subsidiary_entity_id']
        key = str(entity_id) if entity_id else UNTAGGED_KEY
        party = merged.setdefault(key, {
            'key': key,
            'label': (row['subsidiary_entity__display_name']
                      or row['subsidiary_entity__code']
                      or 'Not tagged to a party'),
            'code': row['subsidiary_entity__code'] or None,
            'entity_type': row['subsidiary_entity__entity_type'] or None,
            'amount': ZERO,
            'oldest': row['oldest'],
            'newest': row['newest'],
        })
        party['amount'] += shown
        if row['oldest'] and (not party['oldest'] or row['oldest'] < party['oldest']):
            party['oldest'] = row['oldest']
        if row['newest'] and (not party['newest'] or row['newest'] > party['newest']):
            party['newest'] = row['newest']

    rows = []
    for party in merged.values():
        if party['amount'] == ZERO:
            continue
        rows.append({
            'key': party['key'],
            'label': party['label'],
            'code': party['code'],
            'entity_type': party['entity_type'],
            'value': money(party['amount']),
            'share': ratio(party['amount'], total),
            'oldest_posting': (party['oldest'].isoformat()
                               if party['oldest'] else None),
            'last_movement': (party['newest'].isoformat()
                              if party['newest'] else None),
            'posting_age_days': ((as_of - party['oldest']).days
                                 if as_of and party['oldest'] else None),
            'untagged': party['key'] == UNTAGGED_KEY,
        })

    # The label breaks a tie, so two parties owed the same never swap places
    # between one request and the next.
    rows.sort(key=lambda entry: (-to_decimal(entry['value']), entry['label']))
    return rows, total
