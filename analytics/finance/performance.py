"""
Profitability: what the period earned, what it cost, and what is left.

## Net margin always; gross margin only when the chart says so

A net margin is arithmetic on two totals this ledger definitely has -- income
and expenditure -- and it is reported for every company.

A GROSS margin is not. It needs a cost-of-sales subtotal, which means the chart
of accounts has to distinguish direct cost from overhead, and nothing in the
`Account` model records that distinction: `account_type` is `EXPENDITURE` for
both a bag of cement and the auditor's fee. The only signal available is the
name of an expense ROOT, and a name match is a guess.

So the guess is made, and then declared. `gross_available` is true only when a
root whose name reads as cost of sales was actually found, and the response
names the account it used so a reader can disagree with it.

Since sales and inventory configure their cost-of-sales accounts explicitly
(`ItemCategory.cogs_account`, `SalesAccountingConfig.cogs_account`), those are
used first -- `gross_source: 'configured'` -- and the name guess
(`gross_source: 'name'`) is only the fallback for a company with neither (F-3). When no such root
exists the answer is `gross_available: false` with a reason -- never a gross
margin silently equal to the net one, which would invent a distinction the
chart does not draw and make an unprofitable company look like it merely has
high overheads.

## Why the expense mix is here rather than on the ledger band

`LedgerBand` ranks BALANCES as at a date; this ranks the period's SPEND. On a
construction ledger those are different lists and the second is the one that
answers "where did the money go this quarter".
"""
from django.db.models import Sum

from accounting.reports.base.domain import (
    EXPENSE_TYPES,
    PROFIT_LOSS_TYPES,
    REVENUE_TYPES,
)
from accounting.reports.base.gl import AccountTree

from analytics.core import periods
from analytics.core.cache import DOMAIN_LEDGER, TTL_SERIES
from analytics.core.money import ZERO, money, present, ratio, to_decimal
from analytics.core.provider import AIMetric, register

from .base import TOP_N, FinanceProvider

#: Names that read as cost of sales in an expense chart, lowercase, matched as
#: substrings against the account name. Ordered longest-first only for the
#: reader's benefit -- the match picks the SHALLOWEST account, not the longest
#: phrase, because a subtotal root is what a gross margin needs.
COGS_PHRASES = (
    'cost of goods sold',
    'cost of construction',
    'cost of revenue',
    'cost of sales',
    'direct cost',
    'direct expense',
    'contract cost',
    'cogs',
)


@register
class MarginsProvider(FinanceProvider):
    """`finance.margins` -- income, cost, the two margins, and where the spend went."""

    key = 'finance.margins'
    widget = 'finance.margins'
    cache_domains = (DOMAIN_LEDGER,)
    cache_ttl = TTL_SERIES

    ai_summary = (
        'Income, expenditure and net margin for the selected period, plus a '
        'gross margin when the chart of accounts names a cost-of-sales root, '
        'and where the period\'s spend went.'
    )
    # `gross_margin`/`cogs` are only present when `gross_available` is true --
    # the formatter that reads this must check that flag first, the same way
    # the payload itself does.
    ai_metrics = (
        AIMetric('income', unit='amount'),
        AIMetric('expenditure', unit='amount'),
        AIMetric('result', unit='amount'),
        AIMetric('net_margin', unit='percent'),
        AIMetric('gross_available', unit='boolean'),
        AIMetric('gross_margin', unit='percent'),
        AIMetric('cogs', unit='amount'),
    )
    ai_list_field = 'expense_mix'

    def build(self):
        refusal = self.guard(net_margin=None, gross_available=False)
        if refusal is not None:
            return refusal

        date_from, date_to = self.window()
        income, expenditure = self._income_expenditure(date_from, date_to)
        result = income - expenditure

        gross = self._gross(date_from, date_to, income)

        previous_from, previous_to = periods.previous_range(date_from, date_to)
        previous_income, previous_expenditure = self._income_expenditure(
            previous_from, previous_to)

        return self.ok(
            window=self.window_block(date_from, date_to),
            income=money(income),
            expenditure=money(expenditure),
            result=money(result),
            net_margin=ratio(result, income),
            comparison={
                'window': {
                    'from': previous_from.isoformat(),
                    'to': previous_to.isoformat(),
                    'label': periods.range_description(previous_from, previous_to),
                },
                'income': money(previous_income),
                'expenditure': money(previous_expenditure),
                'result': money(previous_income - previous_expenditure),
                'net_margin': ratio(
                    previous_income - previous_expenditure, previous_income),
            },
            expense_mix=self._expense_mix(date_from, date_to, expenditure),
            basis=self.basis,
            margin_note=(
                'Net margin is the period result as a share of period income. It '
                'is null rather than zero when nothing was posted to an income '
                'account, because a company with no income has no margin -- not '
                'a bad one.'
            ),
            **gross,
        )

    # ------------------------------------------------------------------

    def _income_expenditure(self, date_from, date_to):
        """`(income, expenditure)` as presentation amounts, in one grouped query."""
        rows = (self.gl().base_lines()
                .filter(account__account_type__in=PROFIT_LOSS_TYPES,
                        entry__date__gte=date_from, entry__date__lte=date_to)
                .values('account__account_type')
                .annotate(debit=Sum('debit'), credit=Sum('credit')))

        income, expenditure = ZERO, ZERO
        for row in rows:
            account_type = row['account__account_type']
            shown = present(account_type,
                            to_decimal(row['debit']) - to_decimal(row['credit']))
            if account_type in REVENUE_TYPES:
                income += shown
            elif account_type in EXPENSE_TYPES:
                expenditure += shown
        return income, expenditure

    def _cogs_root(self):
        """
        The expense account that reads as cost of sales, or `None`.

        Shallowest first: a chart with both "Cost of Sales" and "Cost of Sales /
        Materials" wants the parent, because the subtree under it is the whole
        of direct cost. `AccountTree.order` is pre-order, parent before child,
        so the first match walking it is the shallowest one.
        """
        tree = AccountTree(self.company_id, {}, account_types=EXPENSE_TYPES)
        for account in tree.ordered():
            name = (account.name or '').lower()
            if any(phrase in name for phrase in COGS_PHRASES):
                return tree, account
        return tree, None

    def _configured_cogs(self):
        """`(tree, [account ids])` for the cost-of-sales accounts a category or Sales Configuration names."""
        from inventory_management.models import ItemCategory
        from sales.sales_setup.models import SalesAccountingConfig
        ids = set(ItemCategory.objects.filter(company_id=self.company_id, cogs_account__isnull=False)
                  .values_list('cogs_account_id', flat=True))
        ids |= set(SalesAccountingConfig.objects.filter(company_id=self.company_id, cogs_account__isnull=False)
                   .values_list('cogs_account_id', flat=True))
        if not ids:
            return None, []
        tree = AccountTree(self.company_id, {}, account_types=EXPENSE_TYPES)
        return tree, sorted(ids, key=str)

    def _gross(self, date_from, date_to, income):
        """The gross-margin block, available or explained."""
        try:
            tree, configured = self._configured_cogs()
            if configured:
                return self._configured_gross(tree, configured, date_from, date_to, income)
            tree, root = self._cogs_root()
        except Exception:  # pragma: no cover - a malformed chart must not 500 the tile
            return {
                'gross_available': False,
                'gross_reason': 'The chart of accounts could not be read.',
            }

        if root is None:
            return {
                'gross_available': False,
                'gross_reason': (
                    'Gross margin needs a cost-of-sales subtotal, and no expense '
                    'account in this chart is named as one. Every expense here is '
                    'typed EXPENDITURE, which does not distinguish direct cost '
                    'from overhead, so a gross margin cannot be derived without '
                    'inventing that split.'
                ),
            }

        account_ids = tree.descendants_of(root.id)
        signed = self.gl().base_lines().filter(
            account_id__in=list(account_ids),
            entry__date__gte=date_from, entry__date__lte=date_to,
        ).aggregate(debit=Sum('debit'), credit=Sum('credit'))

        cogs = present(root.account_type,
                       to_decimal(signed['debit']) - to_decimal(signed['credit']))
        gross_profit = income - cogs

        return {
            'gross_available': True,
            'gross_source': 'name',
            'cogs': money(cogs),
            'gross_profit': money(gross_profit),
            'gross_margin': ratio(gross_profit, income),
            'cogs_account': {
                'id': str(root.id),
                'code': root.code,
                'label': root.name,
                'account_count': len(account_ids),
            },
            'gross_basis': (
                f'Cost of sales is the subtree under "{root.name}" '
                f'({len(account_ids)} accounts), identified by its name. Nothing '
                f'in the account model marks an expense as direct, so this is a '
                f'reading of the chart rather than a property of it.'
            ),
        }

    def _configured_gross(self, tree, configured, date_from, date_to, income):
        account_ids = set()
        for account_id in configured:
            account_ids |= tree.descendants_of(account_id)
        signed = self.gl().base_lines().filter(
            account_id__in=list(account_ids),
            entry__date__gte=date_from, entry__date__lte=date_to,
        ).aggregate(debit=Sum('debit'), credit=Sum('credit'))
        cogs = to_decimal(signed['debit']) - to_decimal(signed['credit'])
        gross_profit = income - cogs
        first = tree.by_id.get(configured[0])
        return {
            'gross_available': True,
            'gross_source': 'configured',
            'cogs': money(cogs),
            'gross_profit': money(gross_profit),
            'gross_margin': ratio(gross_profit, income),
            'cogs_account': {
                'id': str(configured[0]),
                'code': getattr(first, 'code', ''),
                'label': getattr(first, 'name', '') if len(configured) == 1
                else f'{len(configured)} configured cost-of-sales accounts',
                'account_count': len(account_ids),
            },
            'gross_basis': (
                f'Cost of sales is the {len(account_ids)} account(s) set as cost of sales on item '
                f'categories and in Sales Configuration.'
            ),
        }

    def _expense_mix(self, date_from, date_to, expenditure):
        """The period's largest expense accounts, with each one's share."""
        rows = (self.gl().base_lines()
                .filter(account__account_type__in=EXPENSE_TYPES,
                        entry__date__gte=date_from, entry__date__lte=date_to)
                .values('account_id', 'account__code', 'account__name',
                        'account__account_type')
                .annotate(debit=Sum('debit'), credit=Sum('credit')))

        ranked = []
        for row in rows:
            shown = present(row['account__account_type'],
                            to_decimal(row['debit']) - to_decimal(row['credit']))
            if shown == ZERO:
                continue
            ranked.append({
                'key': str(row['account_id']),
                'code': row['account__code'],
                'label': row['account__name'],
                'value': money(shown),
                'share': ratio(shown, expenditure),
            })
        ranked.sort(key=lambda entry: -to_decimal(entry['value']))
        return ranked[:TOP_N]
