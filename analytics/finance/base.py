"""
What every finance widget shares: the company guard, the ledger query, and the
sentences that explain a figure's basis.

## Nothing here computes an accounting rule

Every figure on this tab comes from `accounting.reports.base` -- `GLQuery` for
the ledger itself and `domain` for the classification vocabulary. That is not
politeness about reuse; it is the only way the dashboard and the statements can
agree. `GLQuery` owns three traps a fresh implementation gets wrong:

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
`domain.REVENUE_TYPES` already spells both. A provider filtering on `'REVENUE'`
would report this company's income as zero and look perfectly healthy doing it.
"""
from accounting.reports.base.domain import balance_statuses
from accounting.reports.base.gl import GLQuery

from analytics.core import periods
from analytics.core.provider import AnalyticsProvider

#: Entry states that count towards a balance.
POSTED_STATUSES = tuple(balance_statuses(include_unposted=False))

#: The same, plus DRAFT/SUBMITTED/RESUBMITTED, for `?include_unposted=true`.
PROVISIONAL_STATUSES = tuple(balance_statuses(include_unposted=True))

#: How many rows a ranked list returns. A summary, not a ledger -- the full list
#: is the general-ledger report behind the same filters.
TOP_N = 8

FEATURE_ACCOUNTING_REPORTS = 'accounting-reports'
FEATURE_CASH_MANAGEMENT = 'cash-management'
FEATURE_BANK_RECONCILIATION = 'bank-reconciliation'
FEATURE_APPROVAL_CENTER = 'approval-center'
FEATURE_PROJECT_REPORTS = 'project-reports'

POSTED_BASIS = (
    'Posted entries only. Figures follow the same rules as the trial balance '
    'and the financial statements, which are built from the same ledger query.'
)

PROVISIONAL_BASIS = (
    'PROVISIONAL: draft and submitted vouchers are included, so these figures '
    'do not agree with the trial balance or any statement. They move no balance '
    'until somebody posts them.'
)


class FinanceProvider(AnalyticsProvider):
    """Everything on the Finance & Accounting tab, for one company."""

    tab = 'finance'
    requires = ((FEATURE_ACCOUNTING_REPORTS, 'view'),)

    # ------------------------------------------------------------------
    # scope

    @property
    def company_ids(self):
        return list(self.context.scoped_company_ids)

    @property
    def company_id(self):
        """
        The single company this widget answers for.

        Safe to use only after `guard()` has returned `None`: a chart of
        accounts belongs to one company, and every provider here opens with
        that check.
        """
        return self.context.company_id or (self.company_ids[0] if self.company_ids else None)

    @property
    def statuses(self):
        return PROVISIONAL_STATUSES if self.context.include_unposted else POSTED_STATUSES

    @property
    def basis(self):
        return PROVISIONAL_BASIS if self.context.include_unposted else POSTED_BASIS

    def gl(self, company_id=None):
        """
        A `GLQuery` for one company, carrying the tab's own dimensions.

        `scope` is the chart-of-accounts scope. An empty dict is NOT "the
        whole chart": `coa_scope_q` reads it as the mother chart and filters
        to it, which is the reports hub's default and so the dashboard's.
        `LedgerProvider.gl` is the one that takes a named chart. Cost centre IS
        threaded through when the reader has chosen one, because that is a
        ledger dimension every line carries.
        """
        company_id = company_id or self.company_id
        return GLQuery(
            company=company_id,
            scope={},
            companies=[company_id],
            cost_center=self.context.cost_center_id or None,
            include_unposted=self.context.include_unposted,
        )

    def window(self):
        """The resolved (from, to) pair every period figure uses."""
        return self.context.resolved_range()

    def granularity(self):
        return self.context.resolved_granularity()

    # ------------------------------------------------------------------
    # the guard every widget opens with

    def guard(self, **empties):
        """
        The refusal, or `None` to carry on.

        Two different refusals, and conflating them is how this went wrong
        before. No company **in the grant** is "there is nothing here for you".
        No company **selected** while holding several is "you have not told me
        which ledger" -- and answering it anyway sums assets across unrelated
        charts of accounts, because `scoped_company_ids` falls back to the whole
        grant.

        `has_scope` is emitted alongside `needs_company` until the last client
        reading it is gone.
        """
        if not self.company_ids:
            return {
                'needs_company': False,
                'has_scope': False,
                'reason': 'No company is in your scope, so there is no ledger to read.',
                **empties,
            }

        if self.context.needs_company:
            return {
                'needs_company': True,
                'has_scope': True,
                'company_count': len(self.context.company_ids),
                'reason': (
                    'A chart of accounts belongs to one company; two cannot be '
                    'added together. Choose a company to see its ledger.'
                ),
                **empties,
            }

        return None

    def ok(self, **payload):
        """A successful payload, with the two guard keys answered negatively."""
        return {'needs_company': False, 'has_scope': True, **payload}

    def unavailable(self, reason, **payload):
        """
        A widget that cannot answer, and why.

        The distinction this exists to keep: "0" says the company is owed
        nothing, or holds no cash, or has no budget. "Not configured" says
        nobody has told the system where to look. The first is a business fact
        and the second is a setup task, and a dashboard that renders the second
        as the first is worse than one that renders nothing.
        """
        return self.ok(available=False, reason=reason, **payload)

    # ------------------------------------------------------------------
    # shared shapes

    def window_block(self, date_from=None, date_to=None):
        if date_from is None or date_to is None:
            date_from, date_to = self.window()
        return {
            'from': date_from.isoformat(),
            'to': date_to.isoformat(),
            'label': periods.range_description(date_from, date_to),
        }
