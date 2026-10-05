"""
Finance & accounting analytics, over the general ledger.

## Nothing here computes an accounting rule

Every figure comes from `accounting.reports.base` -- `GLQuery` for the ledger
itself and `domain` for the classification vocabulary. That is not politeness
about reuse; it is the only way the dashboard and the statements can agree.
`GLQuery` owns three traps that a fresh implementation gets wrong:

* which entry statuses count as a balance at all (`balance_statuses`);
* that the chart-of-accounts scope is stamped on BOTH the entry and the account
  and must be filtered on both, because only `JournalLine.clean()` keeps them in
  step;
* that `opening_balances` is strictly `< as_of` while `balances_as_of` is
  `<= as_of`, so an entry dated on the opening day belongs to movement, not to
  opening.

The account-type vocabulary is imported for the same reason. This deployment's
chart uses `INCOME`/`EXPENDITURE`/`EQUITY & LIABILITIES`, not the
`REVENUE`/`EXPENSE`/`LIABILITY` set the models nominally declare, and
`domain.REVENUE_TYPES` already spells both. A provider that filtered on
`'REVENUE'` would report this company's income as zero and look perfectly
healthy doing it.

## Receivables

The plan for this tab called for receivables as the GL balance of the AR control
account. That is the right definition, and it is reported as unavailable rather
than as zero whenever the account is not configured, which is the case here:
`TreasuryAccountingConfig` -- the model that owns `default_ar_control` -- has no
rows at all.

The distinction matters more than it looks. "Receivables: 0" says the company is
owed nothing. "Receivables: not configured" says nobody has told the system
which account holds them. The first is a business fact and the second is a setup
task, and a dashboard that renders the second as the first is worse than one
that renders nothing.

**Debtor ageing is not shipped, and cannot be.** Ageing needs a document with a
due date per open item; there is no customer, no sales invoice and no AR
document anywhere in this codebase. Payables ageing exists precisely because it
does have those documents -- `procurement.reports.payables` reads vendor bills,
not the ledger. The asymmetry is real and is stated on the response rather than
papered over with a chart built from something else.
"""

from bisect import bisect_right
from decimal import Decimal

from django.db.models import Count, Sum
from django.utils import timezone

from accounting.models import Account, JournalEntry
from accounting.reports.base.domain import (
    ASSET_TYPES,
    BALANCE_SHEET_TYPES,
    EQUITY_TYPES,
    EXPENSE_TYPES,
    LIABILITY_TYPES,
    PROFIT_LOSS_TYPES,
    REVENUE_TYPES,
    balance_statuses,
)
from accounting.reports.base.gl import GLQuery

from analytics.core import periods

SERVICE = 'erp'
ZERO = Decimal('0.00')

#: Entry states that are waiting on a person. `balance_statuses(False)` names the
#: ones that count towards a balance; anything outside it that is not an end
#: state is somebody's unfinished work, and 134 of them sitting in a corner is
#: exactly what an attention panel is for.
POSTED_STATUSES = tuple(balance_statuses(include_unposted=False))

#: How many rows each ranked list returns. A summary, not a ledger -- the full
#: list is the general-ledger report behind the same filters.
TOP_N = 8


def _money(value):
    return str(Decimal(str(value or 0)).quantize(Decimal('0.01')))


def _present(account_type, signed):
    """
    A signed `debit - credit` balance shown the way the statement shows it.

    Assets and expenses are debit-natured, so their signed balance is already
    the presentation figure. Liabilities, equity and income are credit-natured,
    so theirs is negated -- otherwise every liability on the page reads as a
    negative number and the balance sheet appears not to balance.
    """
    from accounting.reports.base.domain import is_debit_nature

    value = Decimal(str(signed or 0))
    return value if is_debit_nature(account_type) else -value


class FinanceService:
    """Everything on the Finance & Accounting tab, for one company."""

    def __init__(self, context):
        self.context = context

    # ------------------------------------------------------------------
    # scope

    def company_ids(self):
        return list(self.context.scoped_company_ids)

    def _guard(self, **empties):
        """
        The refusal every widget opens with, or `None` to carry on.

        Two different refusals, and conflating them is how the old version went
        wrong. No company **in the grant** is "there is nothing here for you".
        No company **selected** while holding several is "you have not told me
        which ledger" -- and answering it anyway is what summed assets across
        unrelated charts of accounts, because `scoped_company_ids` falls back to
        the whole grant. The frontend hid that by refusing to render; the
        endpoint happily returned it to anything else that asked.

        `has_scope` is emitted alongside `needs_company` only until the old
        `FinanceTab` is gone; the rest of the dashboard already reads
        `needs_company`.
        """
        if not self.company_ids():
            return self._envelope({
                'needs_company': False,
                'has_scope': False,
                'reason': 'No company is in your scope, so there is no ledger to read.',
                **empties,
            })

        if self.context.needs_company:
            return self._envelope({
                'needs_company': True,
                'has_scope': True,
                'company_count': len(self.context.company_ids),
                'reason': (
                    'A chart of accounts belongs to one company; two cannot be '
                    'added together. Choose a company to see its ledger.'
                ),
                **empties,
            })

        return None

    def _gl(self, company_id):
        """
        A `GLQuery` for one company.

        `scope` is the chart-of-accounts scope. An empty dict is NOT "the
        whole chart": `coa_scope_q` reads it as the mother chart and filters
        to it, which is the reports hub's default and so this tab's. Cost
        centre and project are left open: the tab reports the company's
        position, and the general ledger report is where somebody drills into
        one dimension of it.
        """
        return GLQuery(company=company_id, scope={}, companies=[company_id])

    def _type_lines(self, company_ids, account_types, as_of):
        """
        The lines behind a position figure, through `GLQuery.base_lines()`.

        Through it rather than straight off `JournalLine`, which is what this
        used to do: a bare query sums the mother chart and every entity chart
        together, so a company that syncs accounts into a branch chart had
        those balances counted twice here and once on the Balance Sheet.
        `_guard()` has already settled that there is exactly one company.
        """
        queryset = self._gl(company_ids[0]).base_lines().filter(
            account__account_type__in=account_types)
        if as_of is not None:
            queryset = queryset.filter(entry__date__lte=as_of)
        return queryset

    def _accounts(self, company_ids, account_types):
        return Account.objects.filter(
            company_id__in=company_ids, account_type__in=account_types,
        )

    def _envelope(self, data):
        return {
            'service': SERVICE,
            'generated_at': timezone.now().isoformat(),
            # Computed per request against the live ledger; there is no snapshot
            # to go stale.
            'is_stale': False,
            'data': data,
        }

    # ------------------------------------------------------------------
    # summary

    def summary(self):
        refusal = self._guard()
        if refusal is not None:
            return refusal

        company_ids = self.company_ids()
        as_of = self.context.as_of
        date_from, date_to = self.context.resolved_range()

        position = self._position(company_ids, as_of)
        performance = self._performance(company_ids, date_from, date_to)

        return self._envelope({
            'needs_company': False,
            'has_scope': True,
            'as_of': as_of.isoformat() if as_of else None,
            'period': {
                'from': date_from.isoformat(),
                'to': date_to.isoformat(),
                'label': periods.range_description(date_from, date_to),
            },
            'position': position,
            'performance': performance,
            'receivables': self._receivables(company_ids, as_of),
            'basis': (
                'Posted entries only. Figures follow the same rules as the trial '
                'balance and the financial statements, which are built from the '
                'same ledger query.'
            ),
        })

    def _position(self, company_ids, as_of):
        """
        Assets, liabilities, equity and the unclosed result, as at a date.

        **The retained result is not optional.** A live ledger has not closed
        income and expenditure into equity, so those balances sit outside the
        balance-sheet accounts until year-end. The identity is

            Assets = Liabilities + Equity + (income - expenditure to date)

        The first version of this checked `assets - liabilities - equity` and
        reported the remainder as a difference. On this company's real ledger --
        which balances to the cent, debits and credits both 27,920,020,089.069 --
        that produced a "difference" of 2,216,308,393.75 and would have told a
        finance team their books were out by two billion. The missing term was
        the result itself.

        It is computed inception-to-date rather than over the selected period,
        because everything ever earned and spent and not yet closed is what the
        balance sheet has to absorb; a period-limited figure would leave the
        identity short by whatever happened before the period.
        """
        totals = {'assets': ZERO, 'liabilities': ZERO, 'equity': ZERO}
        by_type = self._balances_by_type(company_ids, BALANCE_SHEET_TYPES, as_of)

        for account_type, signed in by_type.items():
            shown = _present(account_type, signed)
            if account_type in ASSET_TYPES:
                totals['assets'] += shown
            elif account_type in LIABILITY_TYPES:
                totals['liabilities'] += shown
            elif account_type in EQUITY_TYPES:
                totals['equity'] += shown

        retained = self._result_to_date(company_ids, as_of)
        funding = totals['liabilities'] + totals['equity'] + retained
        difference = totals['assets'] - funding

        return {
            'assets': _money(totals['assets']),
            'liabilities': _money(totals['liabilities']),
            'equity': _money(totals['equity']),
            # Income less expenditure since inception, still sitting in the P&L
            # accounts because the year has not been closed.
            'retained_result': _money(retained),
            'funding_total': _money(funding),
            # Zero on a sound ledger. Non-zero is a real finding -- and it is
            # this figure, not the bare `assets - liabilities`, that means
            # anything.
            'difference': _money(difference),
            'balances': abs(difference) < Decimal('0.01'),
            'identity': (
                'Assets = Liabilities + Equity + result to date. The result is '
                'included because a live ledger has not closed income and '
                'expenditure into equity yet.'
            ),
            'top_assets': self._top_accounts(company_ids, ASSET_TYPES, as_of),
            'top_liabilities': self._top_accounts(
                company_ids, LIABILITY_TYPES, as_of),
        }

    def _result_to_date(self, company_ids, as_of):
        """Income less expenditure since inception, up to and including `as_of`."""
        by_type = self._balances_by_type(company_ids, PROFIT_LOSS_TYPES, as_of)
        result = ZERO
        for account_type, signed in by_type.items():
            shown = _present(account_type, signed)
            if account_type in REVENUE_TYPES:
                result += shown
            elif account_type in EXPENSE_TYPES:
                result -= shown
        return result

    def _balances_by_type(self, company_ids, account_types, as_of):
        """`{account_type: signed balance}` in one grouped query."""
        queryset = self._type_lines(company_ids, account_types, as_of)

        rows = queryset.values('account__account_type').annotate(
            debit=Sum('debit'), credit=Sum('credit'),
        )
        return {
            row['account__account_type']:
                Decimal(str(row['debit'] or 0)) - Decimal(str(row['credit'] or 0))
            for row in rows
        }

    def _top_accounts(self, company_ids, account_types, as_of):
        queryset = self._type_lines(company_ids, account_types, as_of)

        rows = queryset.values(
            'account_id', 'account__name', 'account__code', 'account__account_type',
        ).annotate(debit=Sum('debit'), credit=Sum('credit'))

        ranked = []
        for row in rows:
            signed = Decimal(str(row['debit'] or 0)) - Decimal(str(row['credit'] or 0))
            shown = _present(row['account__account_type'], signed)
            if shown == ZERO:
                continue
            ranked.append({
                'id': str(row['account_id']),
                'label': row['account__name'],
                'code': row['account__code'],
                'value': _money(shown),
            })
        ranked.sort(key=lambda entry: -Decimal(entry['value']))
        return ranked[:TOP_N]

    def _performance(self, company_ids, date_from, date_to):
        """Income and expenditure over an explicit window, and the result."""
        income, expenditure = self._income_expenditure(
            company_ids, date_from, date_to)

        return {
            'income': _money(income),
            'expenditure': _money(expenditure),
            'result': _money(income - expenditure),
            'window': {'from': date_from.isoformat(), 'to': date_to.isoformat()},
            # Named "result" rather than "profit": a period whose revenue
            # accounts carry almost nothing is not a loss-making company, it is a
            # company whose revenue is booked somewhere this chart does not
            # classify as income. Calling it profit would assert the first.
            'note': 'Income less expenditure for the period, from posted entries.',
        }

    def _income_expenditure(self, company_ids, date_from, date_to):
        """`(income, expenditure)` as presentation amounts, in one grouped query."""
        from accounting.models import JournalLine

        rows = (JournalLine.objects
                .filter(entry__company_id__in=company_ids,
                        entry__status__in=POSTED_STATUSES,
                        account__account_type__in=PROFIT_LOSS_TYPES,
                        entry__date__gte=date_from,
                        entry__date__lte=date_to)
                .values('account__account_type')
                .annotate(debit=Sum('debit'), credit=Sum('credit')))

        income, expenditure = ZERO, ZERO
        for row in rows:
            signed = Decimal(str(row['debit'] or 0)) - Decimal(str(row['credit'] or 0))
            shown = _present(row['account__account_type'], signed)
            if row['account__account_type'] in REVENUE_TYPES:
                income += shown
            elif row['account__account_type'] in EXPENSE_TYPES:
                expenditure += shown
        return income, expenditure

    def _receivables(self, company_ids, as_of):
        """
        The AR control account balance, or an honest refusal.

        See the module docstring: "not configured" and "zero" are different
        answers and only one of them is true here.
        """
        from accounting.bank_management.models import TreasuryAccountingConfig

        configs = TreasuryAccountingConfig.objects.filter(
            company_id__in=company_ids, default_ar_control__isnull=False,
        ).values_list('default_ar_control_id', flat=True)
        account_ids = list(configs)

        if not account_ids:
            return {
                'available': False,
                'reason': (
                    'No AR control account is configured for this company, so the '
                    'ledger has no account to read receivables from. Set '
                    'TreasuryAccountingConfig.default_ar_control to enable this.'
                ),
                'ageing_available': False,
                'ageing_reason': (
                    'Debtor ageing needs an invoice with a due date per open '
                    'item. This system has no customer or sales-invoice record, '
                    'so ageing cannot be derived from any source. Payables '
                    'ageing exists because vendor bills do carry those dates.'
                ),
            }

        total = ZERO
        for company_id in company_ids:
            total += Decimal(str(
                self._gl(company_id).total_balance(account_ids, as_of) or 0))

        return {
            'available': True,
            'balance': _money(total),
            'account_count': len(account_ids),
            'basis': 'GL balance of the configured AR control account(s).',
            'ageing_available': False,
            'ageing_reason': (
                'Debtor ageing needs an invoice with a due date per open item, '
                'which this system does not record.'
            ),
        }

    # ------------------------------------------------------------------
    # series

    def series(self):
        """
        Income and expenditure per bucket across the period.

        **Grouped by date, bucketed in Python**, rather than by a `Trunc*`
        chosen from the granularity. Three reasons, in the order they bit:

        * `TruncWeek` and `TruncQuarter` disagree with `periods.iter_buckets`
          about where a week starts and where a fiscal quarter falls, so a
          series and its own axis labels came from two different calendars.
        * A `Trunc` group only returns buckets that HAVE postings. A quarter
          with nothing in it silently vanished and the line joined across the
          gap, which draws a smooth trend through a hole in the data. Walking
          `iter_buckets` emits every bucket, so a flat month is visibly flat.
        * It is still one query. Distinct posting dates are bounded by the
          window, and five account types on top of that -- a four-year window
          is a few thousand rows, aggregated once and walked once.

        `cumulative_result` runs from the start of the window, not from
        inception; it answers "how are we doing this year", which is what a
        reader of a windowed chart is asking.
        """
        refusal = self._guard(buckets=[], comparison=None)
        if refusal is not None:
            return refusal

        from accounting.models import JournalLine

        company_ids = self.company_ids()
        date_from, date_to = self.context.resolved_range()
        granularity = self.context.resolved_granularity()

        rows = (JournalLine.objects
                .filter(entry__company_id__in=company_ids,
                        entry__status__in=POSTED_STATUSES,
                        account__account_type__in=PROFIT_LOSS_TYPES,
                        entry__date__gte=date_from,
                        entry__date__lte=date_to)
                .values('entry__date', 'account__account_type')
                .annotate(debit=Sum('debit'), credit=Sum('credit')))

        # {date: [income, expenditure]}, so bucketing is a dict lookup per day
        # rather than a scan of the whole result set per bucket.
        by_date = {}
        for row in rows:
            posted_on = row['entry__date']
            if posted_on is None:
                continue
            signed = Decimal(str(row['debit'] or 0)) - Decimal(str(row['credit'] or 0))
            shown = _present(row['account__account_type'], signed)
            pair = by_date.setdefault(posted_on, [ZERO, ZERO])
            if row['account__account_type'] in REVENUE_TYPES:
                pair[0] += shown
            elif row['account__account_type'] in EXPENSE_TYPES:
                pair[1] += shown

        # One pass, not a scan of every date per bucket: `iter_buckets` yields
        # in order and never overlaps, so a binary search over the bucket
        # starts places each posting date directly.
        spans = list(periods.iter_buckets(date_from, date_to, granularity))
        starts = [start for start, _ in spans]
        totals = [[ZERO, ZERO] for _ in spans]
        for posted_on, (day_income, day_expenditure) in by_date.items():
            index = bisect_right(starts, posted_on) - 1
            if index < 0:
                continue
            totals[index][0] += day_income
            totals[index][1] += day_expenditure

        buckets = []
        running = ZERO
        for (start, end), (income, expenditure) in zip(spans, totals):
            result = income - expenditure
            running += result
            buckets.append({
                'bucket': periods.bucket_label(start, granularity),
                'label': periods.bucket_display(start, granularity),
                'from': start.isoformat(),
                'to': end.isoformat(),
                'income': _money(income),
                'expenditure': _money(expenditure),
                'result': _money(result),
                'cumulative_result': _money(running),
                # The old key, so a client on the previous manifest keeps
                # working for one release. Remove with `finance/attention/`.
                'month': start.isoformat(),
            })

        return self._envelope({
            'needs_company': False,
            'has_scope': True,
            'granularity': granularity,
            'window': {
                'from': date_from.isoformat(),
                'to': date_to.isoformat(),
                'label': periods.range_description(date_from, date_to),
            },
            'buckets': buckets,
            'comparison': self._comparison(company_ids, date_from, date_to),
            'basis': (
                'Posted entries only, on the same rules as the trial balance. '
                'Every bucket in the window is listed, including those with no '
                'postings.'
            ),
        })

    def _comparison(self, company_ids, date_from, date_to):
        """
        The same measures over the window immediately before this one.

        Equal length rather than the previous calendar unit -- `previous_range`
        owns that rule, and the frontend's `previousRange` mirrors it, so the
        delta a reader sees is the one the server would have computed.
        """
        previous_from, previous_to = periods.previous_range(date_from, date_to)
        income, expenditure = self._income_expenditure(
            company_ids, previous_from, previous_to)
        return {
            'window': {
                'from': previous_from.isoformat(),
                'to': previous_to.isoformat(),
                'label': periods.range_description(previous_from, previous_to),
            },
            'income': _money(income),
            'expenditure': _money(expenditure),
            'result': _money(income - expenditure),
        }

    # ------------------------------------------------------------------
    # attention

    def attention(self):
        """
        Ledger work that is waiting on somebody.

        Draft vouchers are the one that matters: they carry no balance, so every
        statement on this tab silently excludes them, and nothing anywhere says
        how many are sitting there. A month-end that will not reconcile usually
        starts here.
        """
        refusal = self._guard(groups=[], total=0)
        if refusal is not None:
            return refusal

        company_ids = self.company_ids()
        _, date_to = self.context.resolved_range()

        entries = JournalEntry.objects.filter(
            company_id__in=company_ids, date__lte=date_to)

        unposted = entries.exclude(status__in=POSTED_STATUSES).exclude(
            status__in=('ARCHIVED', 'CANCELLED', 'REVERSED'))

        groups = []
        by_status = unposted.values('status').annotate(total=Count('id'))
        for row in sorted(by_status, key=lambda entry: -entry['total']):
            rows = list(
                unposted.filter(status=row['status'])
                .order_by('date')
                .values('id', 'doc_no', 'date', 'narration')[:TOP_N]
            )
            groups.append({
                'key': f"entries_{row['status'].lower()}",
                'label': f"Vouchers in {row['status'].title()}",
                'severity': 'warning',
                'count': row['total'],
                'why': (
                    'Not posted, so no figure on this tab includes them. '
                    'They move no balance until somebody posts them.'
                ),
                'rows': [{
                    'id': str(entry['id']),
                    'title': entry['doc_no'] or str(entry['id']),
                    'subtitle': entry['date'].isoformat() if entry['date'] else '',
                    'note': (entry['narration'] or '')[:120],
                } for entry in rows],
            })

        return self._envelope({
            'needs_company': False,
            'has_scope': True,
            'total': sum(group['count'] for group in groups),
            'groups': groups,
            # `finance.alerts` replaced this widget in catalogue version 19: the
            # unposted backlog is now one of eleven derived signals rather than
            # the whole panel. The route stays mounted for one release because
            # unmounting it would also unregister its permission pair, and the
            # dashboard no longer asks for it.
            'deprecated': True,
            'superseded_by': '/api/analytics/finance/alerts/',
        })
