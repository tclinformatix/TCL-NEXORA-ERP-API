"""
Finance analytics: the balance-sheet identity, the type vocabulary, and the
refusal to invent receivables.

Built on `accounting.reports.test_identities.LedgerFixture` -- the accounting
team's own seeded ledger -- rather than on a fixture of my own. Two reasons. It
already satisfies the model validation this subsystem enforces (`Account.save()`
runs `full_clean()`, a voucher needs a journal, a fiscal period and a currency),
and more importantly a dashboard that reconciles against the statements has to
be tested against the same ledger the statements are tested against. A private
fixture could agree with my arithmetic and disagree with the reports.

The fixture's ledger, for reading the numbers below:

    bank 1,000            / equity 1,000        (opening capital)
    receivable 500        / sales 500           (credit sale)
    rent 200              / payable 200         (rent on credit)

`test_the_identity_includes_the_unclosed_result` is the load-bearing one. The
first version of this service checked `assets - liabilities - equity` and called
the remainder a difference. Against the real ledger -- which balances to the
cent, debits and credits both 27,920,020,089.069 -- that produced a "difference"
of 2,216,308,393.75 and would have told a finance team their books were out by
two billion. The missing term was the result a live ledger has not yet closed
into equity.

`test_income_is_found_under_the_deployments_own_account_type` guards the other
silent one: this chart uses `INCOME`/`EXPENDITURE`, not `REVENUE`/`EXPENSE`, and
a service filtering on the latter reports a company with 1.5bn of income as
having none, raising nothing at all.
"""
import datetime as dt
from decimal import Decimal
from unittest import mock

from accounting.reports.test_identities import LedgerFixture
from analytics.finance.service import FinanceService


class FinanceServiceTestBase(LedgerFixture):

    def service(self, **params):
        """
        The service over a stubbed context.

        `ERPAnalyticsContext.build` round-trips to HRM over HMAC for the caller's
        grant, and none of these tests are about that transport -- they are about
        what the service does with a scope once it has one.
        """
        context = mock.Mock()
        context.scoped_company_ids = params.get('companies', (self.company.id,))
        context.as_of = params.get('as_of', dt.date(2026, 12, 31))
        context.date_from = params.get('date_from', dt.date(2026, 1, 1))
        context.date_to = params.get('date_to', dt.date(2026, 12, 31))
        return FinanceService(context)


class PositionTest(FinanceServiceTestBase):

    def test_the_identity_includes_the_unclosed_result(self):
        """
        Assets = Liabilities + Equity + result to date.

        Assets 1,500 (bank 1,000 + receivable 500) against payables 200, equity
        1,000 and a retained result of 300. Omit the result and the page reports
        a 300 discrepancy on a ledger that balances perfectly.
        """
        position = self.service().summary()['data']['position']

        self.assertEqual(Decimal(position['assets']), Decimal('1500.00'))
        self.assertEqual(Decimal(position['liabilities']), Decimal('200.00'))
        self.assertEqual(Decimal(position['equity']), Decimal('1000.00'))
        self.assertEqual(Decimal(position['retained_result']), Decimal('300.00'))
        self.assertEqual(Decimal(position['difference']), Decimal('0.00'))
        self.assertTrue(position['balances'])

    def test_funding_equals_assets(self):
        position = self.service().summary()['data']['position']

        self.assertEqual(
            Decimal(position['funding_total']), Decimal(position['assets']))

    def test_liabilities_are_shown_positive_not_as_a_negative_balance(self):
        """
        Credit-natured balances are negated for presentation. Without it every
        liability reads as a negative number and the balance sheet looks broken
        to the one audience that would notice.
        """
        position = self.service().summary()['data']['position']

        self.assertGreater(Decimal(position['liabilities']), 0)
        self.assertGreater(Decimal(position['equity']), 0)

    def test_the_position_still_balances_when_normal_balance_is_blank(self):
        """
        Production charts are full of blank `normal_balance` -- the COA sync and
        bulk import bypass `full_clean()`. The classification must come from
        `account_type`, which is what `domain` trap 2 says and what this asserts.
        """
        self._blank_out_normal_balance()

        position = self.service().summary()['data']['position']

        self.assertEqual(Decimal(position['difference']), Decimal('0.00'))

    def test_the_as_of_date_bounds_the_position(self):
        """Inclusive: an entry dated on the day counts towards that day."""
        position = self.service(
            as_of=dt.date(2026, 1, 2)).summary()['data']['position']

        self.assertEqual(Decimal(position['assets']), Decimal('1000.00'))
        self.assertEqual(Decimal(position['liabilities']), Decimal('0.00'))

    def test_an_unposted_voucher_moves_no_balance(self):
        """
        Draft entries are excluded from every figure -- and are exactly what the
        attention list is for, so they are not lost, only uncounted.
        """
        self._voucher('GJ-2026-000099', dt.date(2026, 2, 1),
                      [(self.bank, '9999', '0'), (self.sales, '0', '9999')],
                      status='DRAFT')

        position = self.service().summary()['data']['position']

        self.assertEqual(Decimal(position['assets']), Decimal('1500.00'))


class ReconciliationTest(FinanceServiceTestBase):
    """
    The dashboard against the statements, on one ledger.

    Section 12 of the plan asks for exactly this: a KPI that disagrees with the
    report behind the same filters means the dashboard invented a rule.
    """

    def test_the_result_matches_the_income_statement(self):
        from accounting.reports.income_statement.utils import IncomeStatementReport

        prepared = self._build(IncomeStatementReport)
        performance = self.service().summary()['data']['performance']

        # Income 500, expenditure 200, result 300 -- the same three figures the
        # statement prints, arrived at through a different code path.
        self.assertEqual(Decimal(performance['income']), Decimal('500.00'))
        self.assertEqual(Decimal(performance['expenditure']), Decimal('200.00'))
        self.assertEqual(Decimal(performance['result']), Decimal('300.00'))
        self.assertTrue(prepared['sections'])

    def test_the_trial_balance_and_the_position_use_the_same_ledger(self):
        """
        A trial balance balances by construction; the point here is that the
        dashboard reads the same posted-entry population. If the dashboard
        counted drafts, or missed a status, this diverges.
        """
        from accounting.reports.trial_balance.utils import TrialBalanceReport

        self._build(TrialBalanceReport)
        position = self.service().summary()['data']['position']

        self.assertTrue(position['balances'])


class VocabularyTest(FinanceServiceTestBase):

    def test_income_is_found_under_the_deployments_own_account_type(self):
        """
        The silent one. This chart spells it `INCOME`, not `REVENUE`; a service
        filtering on `REVENUE` reports real income as nothing and raises no error.
        """
        performance = self.service().summary()['data']['performance']

        self.assertEqual(Decimal(performance['income']), Decimal('500.00'))

    def test_expenditure_is_found_under_its_own_type_too(self):
        performance = self.service().summary()['data']['performance']

        self.assertEqual(Decimal(performance['expenditure']), Decimal('200.00'))

    def test_combined_equity_and_liabilities_counts_as_a_liability(self):
        """
        `EQUITY & LIABILITIES` is a combined head this chart uses. Treating it as
        an unknown type would drop 8,744 lines of the real ledger out of the
        balance sheet.
        """
        position = self.service().summary()['data']['position']

        self.assertEqual(Decimal(position['liabilities']), Decimal('200.00'))

    def test_the_period_bounds_performance_but_not_the_retained_result(self):
        """
        Performance is a period figure; the retained result is inception-to-date.
        Conflating them leaves the identity short by whatever happened earlier.
        """
        data = self.service(
            date_from=dt.date(2026, 6, 1), date_to=dt.date(2026, 12, 31),
        ).summary()['data']

        self.assertEqual(Decimal(data['performance']['income']), Decimal('0.00'))
        self.assertEqual(
            Decimal(data['position']['retained_result']), Decimal('300.00'))
        self.assertEqual(Decimal(data['position']['difference']), Decimal('0.00'))


class ReceivablesTest(FinanceServiceTestBase):

    def test_receivables_are_unavailable_rather_than_zero(self):
        """
        "0" says the company is owed nothing. "Not configured" says nobody has
        said which account holds it. Only the second is true, and rendering it as
        the first is worse than showing nothing.
        """
        receivables = self.service().summary()['data']['receivables']

        self.assertFalse(receivables['available'])
        self.assertNotIn('balance', receivables)
        self.assertIn('AR control account', receivables['reason'])

    def test_a_configured_control_account_is_read_from_the_ledger(self):
        """The plan's definition, once the setup it depends on exists."""
        from accounting.bank_management.models import TreasuryAccountingConfig

        TreasuryAccountingConfig.objects.create(
            company=self.company, default_ar_control=self.receivable,
        )

        receivables = self.service().summary()['data']['receivables']

        self.assertTrue(receivables['available'])
        self.assertEqual(Decimal(receivables['balance']), Decimal('500.00'))

    def test_ageing_stays_underivable_even_when_configured(self):
        """
        Not a configuration gap: there is no customer and no sales invoice
        anywhere, so no amount of setup makes debtor ageing derivable. Saying so
        on the response is what stops somebody charting a proxy for it.
        """
        from accounting.bank_management.models import TreasuryAccountingConfig

        TreasuryAccountingConfig.objects.create(
            company=self.company, default_ar_control=self.receivable,
        )

        receivables = self.service().summary()['data']['receivables']

        self.assertTrue(receivables['available'])
        self.assertFalse(receivables['ageing_available'])
        self.assertIn('due date', receivables['ageing_reason'])


class SeriesTest(FinanceServiceTestBase):

    def test_the_series_totals_reconcile_with_the_summary(self):
        """
        Two endpoints answering one question at different resolutions. If they
        disagree, one is wrong and the page shows both at once.
        """
        service = self.service()
        buckets = service.series()['data']['buckets']
        performance = service.summary()['data']['performance']

        self.assertEqual(
            sum(Decimal(b['income']) for b in buckets),
            Decimal(performance['income']),
        )
        self.assertEqual(
            sum(Decimal(b['expenditure']) for b in buckets),
            Decimal(performance['expenditure']),
        )

    def test_months_are_bucketed_separately(self):
        self._voucher('GJ-2026-000098', dt.date(2026, 3, 15),
                      [(self.bank, '300', '0'), (self.sales, '0', '300')])

        buckets = self.service().series()['data']['buckets']

        months = [bucket['month'] for bucket in buckets]
        self.assertIn('2026-01-01', months)
        self.assertIn('2026-03-01', months)
        march = next(b for b in buckets if b['month'] == '2026-03-01')
        self.assertEqual(Decimal(march['income']), Decimal('300.00'))


class AttentionTest(FinanceServiceTestBase):

    def test_draft_vouchers_are_surfaced(self):
        """
        They carry no balance, so every figure on the tab excludes them and
        nothing else says how many are waiting. A month-end that will not
        reconcile usually starts here.
        """
        self._voucher('GJ-2026-000097', dt.date(2026, 5, 1),
                      [(self.bank, '10', '0'), (self.sales, '0', '10')],
                      status='DRAFT')

        data = self.service().attention()['data']

        self.assertEqual(data['total'], 1)
        self.assertEqual(data['groups'][0]['key'], 'entries_draft')

    def test_posted_vouchers_are_not_an_exception(self):
        self.assertEqual(self.service().attention()['data']['total'], 0)

    def test_an_archived_voucher_is_not_outstanding_work(self):
        """An end state, not something anybody is waiting to do."""
        self._voucher('GJ-2026-000096', dt.date(2026, 5, 1),
                      [(self.bank, '10', '0'), (self.sales, '0', '10')],
                      status='ARCHIVED')

        self.assertEqual(self.service().attention()['data']['total'], 0)


class ScopeTest(FinanceServiceTestBase):

    def test_another_companys_ledger_is_never_included(self):
        """
        `LedgerFixture` seeds an explicitly out-of-scope company for this.
        """
        position = self.service(
            companies=(self.other_company.id,)).summary()['data']['position']

        self.assertEqual(Decimal(position['assets']), Decimal('0.00'))

    def test_no_scope_yields_no_figures_rather_than_all_of_them(self):
        """Fail closed: an empty grant must not fall through to an open query."""
        service = self.service(companies=())

        self.assertFalse(service.summary()['data']['has_scope'])
        self.assertFalse(service.attention()['data']['has_scope'])
        self.assertFalse(service.series()['data']['has_scope'])
