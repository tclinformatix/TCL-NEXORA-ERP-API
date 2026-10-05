"""
`finance.position` and `finance.performance`: the statements' own totals, asked
for by date, fiscal year and chart.

The load-bearing tests are the parity ones. These providers exist so a figure
quoted in a sentence is the figure on the Balance Sheet or Income Statement
behind it; a provider that agreed with its own arithmetic and not with the
report would pass every other test here and be wrong in the only way that
matters. So `ParityTest` builds the real report on the same ledger and compares.

Built on `LedgerFixture`, for the reason `test_finance.py` gives:

    bank 1,000            / equity 1,000        (2 Jan 2026, opening capital)
    receivable 500        / sales 500           (10 Jan 2026, credit sale)
    rent 200              / payable 200         (15 Jan 2026, rent on credit)

with one fiscal year, calendar 2026, flagged active.
"""
import datetime as dt
from decimal import Decimal
from unittest import mock

from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from django.contrib.contenttypes.models import ContentType

from report_engine.formatting import fmt_number

from accounting.bank_management.models import TreasuryAccountingConfig
from accounting.models import Account, FiscalYear, JournalEntry
from accounting.subsidiary_ledger_management.models import (
    SubsidiaryEntity,
    SubsidiaryEntityType,
)
from accounting.reports.balance_sheet.utils import BalanceSheetReport
from accounting.reports.income_statement.utils import IncomeStatementReport
from analytics.core.context import AS_OF_EXPLICIT, ERPAnalyticsContext
from analytics.core.errors import BadParameter
from analytics.core.provider import get_provider
from analytics.finance import registry  # noqa: F401  (import side effect populates PROVIDERS)
from analytics.finance.ledger import PartyBalancesProvider
from procurement.purchase_payable.models import ProcurementAccountingConfig
from project_management.models import Project

from .test_finance import FinanceServiceTestBase

POSITION = 'finance.position'
PERFORMANCE = 'finance.performance'
PARTY_BALANCES = 'finance.party_balances'
ACCOUNT_BALANCE = 'finance.account_balance'

BRANCH = {'coa_entity_type': 'LOCATION', 'coa_entity_id': 'loc-1', 'reference_id': 'L1'}
BRANCH_TOKEN = 'LOCATION|loc-1|L1'


class LedgerTestBase(FinanceServiceTestBase):

    def context(self, **params):
        """
        `FinanceServiceTestBase.context`, plus the ledger parameters.

        `as_of` passed here is an EXPLICIT one, the way `?as_of=` is; `today`
        moves the default instead. The two are different questions to a ledger
        provider and the base helper cannot tell them apart.
        """
        today = params.pop('today', dt.date(2026, 12, 31))
        extra = dict(params.pop('extra', {}))
        if 'as_of' in params:
            extra[AS_OF_EXPLICIT] = True
        else:
            params['as_of'] = today
        # A ledger question carries its own window or none at all.
        params.setdefault('date_from', None)
        params.setdefault('date_to', None)

        context = super().context(**params)
        object.__setattr__(context, 'extra', extra)
        return context

    def provider(self, key, **params):
        return get_provider(key)(self.context(**params))

    def position(self, **params):
        return self.provider(POSITION, **params).build()

    def performance(self, **params):
        return self.provider(PERFORMANCE, **params).build()

    def parties(self, **params):
        return self.provider(PARTY_BALANCES, **params).build()

    def account(self, account, **params):
        extra = {'account': account, **params.pop('extra', {})}
        return self.provider(ACCOUNT_BALANCE, extra=extra, **params).build()

    # -- fixtures the base ledger does not have -------------------------

    def party(self, name, code='', entity_type=SubsidiaryEntityType.SUPPLIER):
        return SubsidiaryEntity.objects.create(
            company=self.company, entity_type=entity_type,
            content_type=ContentType.objects.get_for_model(Project),
            object_id=f'{entity_type}-{name}', display_name=name, code=code)

    def tagged(self, doc_no, on_date, account, debit, credit, contra, party):
        """A balanced voucher whose `account` leg is tagged to `party`."""
        entry = self._voucher(
            doc_no, on_date, [(account, debit, credit), (contra, credit, debit)])
        entry.lines.filter(account=account).update(subsidiary_entity=party)
        return entry

    def ap_config(self, **accounts):
        accounts.setdefault('grni_ap_account', self.payable)
        return ProcurementAccountingConfig.objects.create(
            company=self.company, **accounts)

    def suppliers(self):
        """
        Payables of 1,350 on the control account:

            Acme   900   credit, on an invoice for rent
            Beta   400   credit, likewise
            Gamma  150   DEBIT -- an advance paid to them
            (none) 200   the fixture's untagged rent
        """
        self.ap_config()
        self.acme = self.party('Acme Ltd', code='SUP-001')
        self.beta = self.party('Beta Traders', code='SUP-002')
        self.gamma = self.party('Gamma Steel', code='SUP-003')
        day = dt.date(2026, 2, 1)
        self.tagged('GJ-2026-000070', day, self.payable, '0', '900', self.rent, self.acme)
        self.tagged('GJ-2026-000071', day, self.payable, '0', '400', self.rent, self.beta)
        self.tagged('GJ-2026-000072', day, self.payable, '150', '0', self.bank, self.gamma)

    def prior_year(self):
        """Calendar 2025, with a 300 cash sale and 100 of rent paid in it."""
        year = FiscalYear.objects.create(
            company=self.company, start_date=dt.date(2025, 1, 1),
            end_date=dt.date(2025, 12, 31))
        self._voucher('GJ-2025-000001', dt.date(2025, 6, 1),
                      [(self.bank, '300', '0'), (self.sales, '0', '300')])
        self._voucher('GJ-2025-000002', dt.date(2025, 6, 2),
                      [(self.rent, '100', '0'), (self.bank, '0', '100')])
        return year

    def branch_chart(self):
        """
        A second chart of accounts holding 700 of cash against 700 of capital.

        Stamped with `update()` because `Account.save()` rewrites the scope
        fields from `CompanyAccountingConfig`, and the point here is what a
        READ does with an entity chart, not how one comes to exist.
        """
        cash = self._account('19', 'Branch Cash', 'ASSET')
        capital = self._account('69', 'Branch Capital', 'EQUITY')
        Account.objects.filter(pk__in=[cash.pk, capital.pk]).update(
            coa_entity_name='Dhaka Branch', **BRANCH)

        entry = self._voucher('GJ-2026-000050', dt.date(2026, 3, 1),
                              [(cash, '700', '0'), (capital, '0', '700')])
        JournalEntry.objects.filter(pk=entry.pk).update(**BRANCH)


# ══════════════════════════════════════════════════════════════════════════
# the reports hub


class ParityTest(LedgerTestBase):

    def assert_matches_balance_sheet(self, position, prepared):
        for card, key in (('Total Assets', 'assets'),
                          ('Total Liabilities', 'liabilities'),
                          ('Total Equity', 'equity_total'),
                          ('Assets − (Liabilities + Equity)', 'difference')):
            with self.subTest(card=card):
                self.assertEqual(
                    fmt_number(Decimal(position[key])), self._card(prepared, card))

    def test_position_is_the_balance_sheets_own_totals(self):
        position = self.position()

        self.assert_matches_balance_sheet(position, self._build(BalanceSheetReport))
        self.assertEqual(Decimal(position['assets']), Decimal('1500.00'))
        self.assertEqual(Decimal(position['liabilities']), Decimal('200.00'))
        self.assertEqual(Decimal(position['equity_total']), Decimal('1300.00'))

    def test_a_balanced_ledger_reports_no_difference(self):
        position = self.position()

        self.assertEqual(Decimal(position['difference']), Decimal('0.00'))
        self.assertTrue(position['balances'])
        self.assertFalse(position['negative_equity'])

    def test_profit_earned_before_the_year_is_brought_forward(self):
        """
        Nothing closes a year here, so last year's result is still sitting in
        the income and expenditure accounts. Equity has to absorb it as
        retained earnings, and the split has to agree with the report's.
        """
        self.prior_year()

        position = self.position()
        prepared = self._build(BalanceSheetReport)

        self.assert_matches_balance_sheet(position, prepared)
        self.assertEqual(Decimal(position['retained_brought_forward']), Decimal('200.00'))
        self.assertEqual(Decimal(position['profit_for_period']), Decimal('300.00'))
        self.assertEqual(Decimal(position['equity_posted']), Decimal('1000.00'))
        self.assertEqual(Decimal(position['equity_total']), Decimal('1500.00'))
        self.assertTrue(position['balances'])

    def test_performance_is_the_income_statements_bottom_line(self):
        performance = self.performance()
        prepared = self._build(IncomeStatementReport)

        for card, key in (('Revenue', 'income'), ('Expenses', 'expenses'),
                          ('Profit / (Loss)', 'profit')):
            with self.subTest(card=card):
                self.assertEqual(
                    fmt_number(Decimal(performance[key])), self._card(prepared, card))
        self.assertEqual(Decimal(performance['profit']), Decimal('300.00'))
        self.assertAlmostEqual(performance['margin'], 60.0)
        self.assertFalse(performance['loss'])

    def test_the_two_providers_agree_on_the_periods_profit(self):
        self.assertEqual(
            self.position()['profit_for_period'], self.performance()['profit'])


# ══════════════════════════════════════════════════════════════════════════
# position


class PositionTest(LedgerTestBase):

    def test_an_explicit_date_bounds_the_position(self):
        position = self.position(as_of=dt.date(2026, 1, 2))

        self.assertEqual(position['as_of'], '2026-01-02')
        self.assertEqual(Decimal(position['assets']), Decimal('1000.00'))
        self.assertEqual(Decimal(position['liabilities']), Decimal('0.00'))
        self.assertEqual(Decimal(position['profit_for_period']), Decimal('0.00'))

    def test_with_no_date_it_is_as_at_today_not_the_years_end(self):
        position = self.position(today=dt.date(2026, 1, 12))

        self.assertEqual(position['as_of'], '2026-01-12')
        self.assertEqual(Decimal(position['assets']), Decimal('1500.00'))
        self.assertEqual(Decimal(position['liabilities']), Decimal('0.00'))

    def test_a_closed_fiscal_year_is_stated_at_its_last_day(self):
        self.prior_year()

        position = self.position(extra={'fy': 'previous'})

        self.assertEqual(position['as_of'], '2025-12-31')
        self.assertEqual(position['period_start'], '2025-01-01')
        self.assertEqual(Decimal(position['assets']), Decimal('200.00'))
        self.assertEqual(Decimal(position['profit_for_period']), Decimal('200.00'))
        self.assertTrue(position['balances'])

    def test_a_date_in_another_year_splits_equity_on_that_years_start(self):
        """
        `as_of` alone, in 2025, while the current year is 2026. Splitting on
        2026's start would call 2025's profit "brought forward" as at a date
        before the year it was supposedly brought forward into.
        """
        self.prior_year()

        position = self.position(as_of=dt.date(2025, 6, 30))

        self.assertEqual(position['period_start'], '2025-01-01')
        self.assertEqual(Decimal(position['retained_brought_forward']), Decimal('0.00'))
        self.assertEqual(Decimal(position['profit_for_period']), Decimal('200.00'))
        self.assertIn('FY2025', position['fiscal_year'])

    def test_the_largest_accounts_carry_their_share(self):
        position = self.position()

        self.assertEqual(
            [(row['code'], Decimal(row['value'])) for row in position['top_assets']],
            [('11', Decimal('1000.00')), ('12', Decimal('500.00'))])
        self.assertAlmostEqual(position['top_assets'][0]['share'], 1000 / 1500 * 100)
        self.assertEqual(position['top_liabilities'][0]['name'], 'Payables')
        self.assertAlmostEqual(position['liabilities_to_assets'], 200 / 1500 * 100)

    def test_no_share_is_given_of_a_section_that_nets_a_contrary_balance(self):
        """
        An overdrawn second bank account: assets net to 1,100, and "Bank is
        91% and Receivables 45% of total assets" would both be arithmetic.
        """
        overdraft = self._account('14', 'Overdrawn Bank', 'ASSET', parent=self.assets)
        self._voucher('GJ-2026-000062', dt.date(2026, 2, 1),
                      [(self.rent, '400', '0'), (overdraft, '0', '400')])

        position = self.position()

        self.assertEqual(Decimal(position['assets']), Decimal('1100.00'))
        self.assertEqual([row['share'] for row in position['top_assets']], [None] * 3)
        self.assertEqual(Decimal(position['top_assets'][-1]['value']), Decimal('-400.00'))
        # Liabilities have no contrary balance, so theirs is still stated.
        self.assertAlmostEqual(position['top_liabilities'][0]['share'], 100.0)

    def test_a_header_is_not_ranked_alongside_its_own_children(self):
        names = {row['name'] for row in self.position()['top_assets']}

        self.assertNotIn('Assets', names)

    def test_negative_equity_is_flagged(self):
        self._voucher('GJ-2026-000060', dt.date(2026, 2, 1),
                      [(self.rent, '5000', '0'), (self.payable, '0', '5000')])

        position = self.position()

        self.assertTrue(position['negative_equity'])
        self.assertTrue(position['balances'])

    def test_a_one_sided_line_is_reported_as_a_difference(self):
        self._voucher('GJ-2026-000061', dt.date(2026, 2, 1), [(self.bank, '40', '0')])

        position = self.position()

        self.assertEqual(Decimal(position['difference']), Decimal('40.00'))
        self.assertFalse(position['balances'])

    def test_more_than_one_company_and_none_chosen_is_refused(self):
        position = self.position(
            companies=(self.company.id, self.other_company.id), company_id=None)

        self.assertTrue(position['needs_company'])
        self.assertFalse(position['available'])


# ══════════════════════════════════════════════════════════════════════════
# performance


class PerformanceTest(LedgerTestBase):

    def test_a_single_day(self):
        day = dt.date(2026, 1, 15)

        performance = self.performance(date_from=day, date_to=day)

        self.assertEqual(Decimal(performance['income']), Decimal('0.00'))
        self.assertEqual(Decimal(performance['expenses']), Decimal('200.00'))
        self.assertTrue(performance['loss'])
        self.assertIsNone(performance['margin'])
        self.assertEqual(performance['window']['from'], '2026-01-15')
        self.assertEqual(performance['window']['to'], '2026-01-15')

    def test_the_current_year_stops_at_today(self):
        performance = self.performance(today=dt.date(2026, 1, 12))

        self.assertEqual(performance['window']['to'], '2026-01-12')
        self.assertTrue(performance['to_date'])
        self.assertEqual(Decimal(performance['expenses']), Decimal('0.00'))
        self.assertEqual(Decimal(performance['profit']), Decimal('500.00'))

    def test_a_finished_year_is_not_marked_to_date(self):
        performance = self.performance()

        self.assertEqual(performance['window']['to'], '2026-12-31')
        self.assertFalse(performance['to_date'])

    def test_explicit_dates_are_used_as_given_even_past_today(self):
        performance = self.performance(
            today=dt.date(2026, 1, 12),
            date_from=dt.date(2026, 1, 1), date_to=dt.date(2026, 3, 31))

        self.assertEqual(performance['window']['to'], '2026-03-31')
        self.assertEqual(Decimal(performance['expenses']), Decimal('200.00'))

    def test_no_comparison_unless_asked(self):
        performance = self.performance()

        self.assertNotIn('comparison', performance)
        self.assertNotIn('change', performance)

    def test_prior_year_compares_the_same_stretch_of_last_year(self):
        """
        Asked on 30 June, "this year against last" is January-June against
        January-June. Against the whole of last year it would report a fall
        that is only the calendar.
        """
        self.prior_year()

        performance = self.performance(
            today=dt.date(2026, 6, 30), extra={'comparative': 'prior_year'})

        comparison = performance['comparison']
        self.assertEqual(comparison['from'], '2025-01-01')
        self.assertEqual(comparison['to'], '2025-06-30')
        self.assertEqual(Decimal(comparison['profit']), Decimal('200.00'))

        change = performance['change']
        self.assertEqual(Decimal(change['profit']['amount']), Decimal('100.00'))
        self.assertAlmostEqual(change['profit']['pct'], 50.0)
        self.assertEqual(change['profit']['direction'], 'up')
        self.assertEqual(Decimal(change['income']['amount']), Decimal('200.00'))

    def test_the_biggest_movers_are_named(self):
        self.prior_year()

        performance = self.performance(
            today=dt.date(2026, 6, 30), extra={'comparative': 'prior_year'})

        first = performance['top_changes'][0]
        self.assertEqual(first['name'], 'Sales')
        self.assertEqual(first['section'], 'income')
        self.assertEqual(Decimal(first['change']), Decimal('200.00'))

    def test_growth_from_nothing_has_no_percentage(self):
        performance = self.performance(extra={'comparative': 'prior_year'})

        self.assertIsNone(performance['change']['income']['pct'])
        self.assertEqual(performance['change']['income']['direction'], 'up')

    def test_an_unknown_comparison_is_a_400(self):
        with self.assertRaises(BadParameter):
            self.performance(extra={'comparative': 'last_decade'})

    def test_the_largest_expense_is_named(self):
        performance = self.performance()

        self.assertEqual(performance['top_expenses'][0]['name'], 'Rent')
        self.assertAlmostEqual(performance['top_expenses'][0]['share'], 100.0)
        self.assertEqual(performance['top_revenue'][0]['name'], 'Sales')


# ══════════════════════════════════════════════════════════════════════════
# fiscal years


class FiscalYearTest(LedgerTestBase):

    def test_current_previous_and_an_end_year_each_resolve(self):
        self.prior_year()

        for selector, expected in (('current', 'FY2026'), ('previous', 'FY2025'),
                                   ('2026', 'FY2026'), ('2025', 'FY2025')):
            with self.subTest(fy=selector):
                performance = self.performance(extra={'fy': selector})
                self.assertTrue(performance['available'])
                self.assertTrue(performance['fiscal_year'].startswith(expected))

    def test_the_label_spells_out_the_dates(self):
        performance = self.performance(extra={'fy': 'current'})

        self.assertEqual(performance['fiscal_year'], 'FY2026 (1 Jan 2026 – 31 Dec 2026)')

    def test_a_year_that_is_not_set_up_is_unavailable_not_guessed(self):
        performance = self.performance(extra={'fy': '2019'})

        self.assertFalse(performance['available'])
        self.assertIn('FY2026', performance['reason'])
        self.assertNotIn('income', performance)

    def test_no_year_before_the_first_is_unavailable(self):
        position = self.position(extra={'fy': 'previous'})

        self.assertFalse(position['available'])

    def test_nonsense_is_a_400(self):
        with self.assertRaises(BadParameter):
            self.performance(extra={'fy': 'soon'})

    def test_a_named_year_wins_over_stale_dates(self):
        self.prior_year()

        performance = self.performance(
            extra={'fy': 'previous'},
            date_from=dt.date(2026, 1, 1), date_to=dt.date(2026, 1, 31))

        self.assertEqual(performance['window']['from'], '2025-01-01')

    def test_a_company_with_no_fiscal_year_has_no_this_year(self):
        performance = self.performance(companies=(self.other_company.id,))

        self.assertFalse(performance['available'])
        self.assertIn('explicit dates', performance['reason'])

    def test_it_still_answers_explicit_dates(self):
        performance = self.performance(
            companies=(self.other_company.id,),
            date_from=dt.date(2026, 1, 1), date_to=dt.date(2026, 1, 31))

        self.assertTrue(performance['available'])
        self.assertIsNone(performance['fiscal_year'])

    def test_a_position_needs_no_fiscal_year_unless_one_is_named(self):
        """Total assets on a day is a fact about the ledger, not the calendar."""
        position = self.position(companies=(self.other_company.id,))
        self.assertTrue(position['available'])
        self.assertIsNone(position['period_start'])

        named = self.position(companies=(self.other_company.id,), extra={'fy': 'current'})
        self.assertFalse(named['available'])


# ══════════════════════════════════════════════════════════════════════════
# chart of accounts


class ChartScopeTest(LedgerTestBase):

    def setUp(self):
        self.branch_chart()

    def test_the_mother_chart_is_the_default(self):
        position = self.position()

        self.assertEqual(position['chart'], 'Mother COA')
        self.assertEqual(Decimal(position['assets']), Decimal('1500.00'))
        self.assertTrue(position['balances'])

    def test_a_hub_token_selects_an_entity_chart(self):
        position = self.position(extra={'coa_entity': BRANCH_TOKEN})

        self.assertEqual(Decimal(position['assets']), Decimal('700.00'))
        self.assertEqual(Decimal(position['equity_total']), Decimal('700.00'))
        self.assertIn('Dhaka Branch', position['chart'])
        self.assertIn('Dhaka Branch', position['basis'])

    def test_a_chart_can_be_named_the_way_somebody_would_say_it(self):
        for spoken in ('dhaka branch', 'DHAKA', 'Location — Dhaka Branch (L1)'):
            with self.subTest(coa_entity=spoken):
                position = self.position(extra={'coa_entity': spoken})
                self.assertEqual(Decimal(position['assets']), Decimal('700.00'))

    def test_mother_can_be_named_too(self):
        for spoken in ('mother', 'Mother COA'):
            with self.subTest(coa_entity=spoken):
                position = self.position(extra={'coa_entity': spoken})
                self.assertEqual(Decimal(position['assets']), Decimal('1500.00'))

    def test_an_unknown_chart_is_refused_with_the_ones_that_exist(self):
        with self.assertRaises(BadParameter) as raised:
            self.position(extra={'coa_entity': 'chittagong'})

        self.assertIn('Dhaka Branch', raised.exception.detail)
        self.assertIn('Mother COA', raised.exception.detail)

    def test_a_token_for_a_chart_that_does_not_exist_is_a_400(self):
        with self.assertRaises(BadParameter):
            self.position(extra={'coa_entity': 'LOCATION|nope|L9'})

    def test_performance_follows_the_same_chart(self):
        performance = self.performance(extra={'coa_entity': 'dhaka'})

        self.assertEqual(Decimal(performance['income']), Decimal('0.00'))

    def test_the_dashboard_no_longer_adds_an_entity_chart_to_the_mother_one(self):
        """
        `FinanceService` used to read `JournalLine` directly, with no chart
        scope, so this branch's 700 was counted into the company's assets --
        while the Balance Sheet behind the same tab left it out.
        """
        position = self.service().summary()['data']['position']

        self.assertEqual(Decimal(position['assets']), Decimal('1500.00'))
        self.assertEqual(Decimal(position['equity']), Decimal('1000.00'))
        self.assertNotIn('Branch Cash', {row['label'] for row in position['top_assets']})
        self.assertTrue(position['balances'])


# ══════════════════════════════════════════════════════════════════════════
# the cache key and the request


class CacheKeyTest(LedgerTestBase):

    def key(self, provider=PERFORMANCE, **params):
        return self.provider(provider, **params).cache_key()

    def test_the_same_question_shares_an_entry(self):
        self.assertEqual(
            self.key(extra={'fy': 'Current'}), self.key(extra={'fy': 'current '}))

    def test_every_ledger_parameter_separates_entries(self):
        plain = self.key()

        for name, value in (('fy', 'previous'), ('coa_entity', 'dhaka'),
                            ('account', '2101'), ('party', 'acme'),
                            ('entity_type', 'customer'), ('comparative', 'prior_year'),
                            ('include_grir', 'true')):
            with self.subTest(param=name):
                self.assertNotEqual(plain, self.key(extra={name: value}))

    def test_two_accounts_never_share_an_entry(self):
        self.assertNotEqual(
            self.key(extra={'account': '2101'}), self.key(extra={'account': '2102'}))

    def test_an_explicit_date_is_not_the_default_that_equals_it(self):
        day = dt.date(2026, 6, 30)

        self.assertNotEqual(
            self.key(POSITION, today=day), self.key(POSITION, as_of=day))


class RequestParametersTest(LedgerTestBase):
    """`ERPAnalyticsContext.build` is what carries a ledger parameter to a provider."""

    def build(self, **query):
        request = Request(APIRequestFactory().get('/api/ai-access/query/', query))
        request.user = self.user
        access = mock.Mock()
        access.get_user_company.return_value = (self.company, [self.company])
        access.get_user_location.return_value = (None, [])
        with mock.patch('analytics.core.context.UserAccessServiceUtils',
                        return_value=access), \
                mock.patch.object(ERPAnalyticsContext, '_resolve_permissions',
                                  return_value=frozenset()), \
                mock.patch.object(ERPAnalyticsContext, '_locations_unrestricted',
                                  return_value=True):
            return ERPAnalyticsContext.build(request, today=dt.date(2026, 12, 31))

    def test_ledger_parameters_reach_extra_trimmed(self):
        context = self.build(fy=' previous ', coa_entity='Dhaka Branch', account='2101')

        self.assertEqual(
            context.extra,
            {'fy': 'previous', 'coa_entity': 'Dhaka Branch', 'account': '2101'})

    def test_they_are_reported_as_filters_applied(self):
        applied = self.build(fy='2026').filters_applied()

        self.assertEqual(applied['fy'], '2026')
        self.assertNotIn('account', applied)

    def test_an_absent_as_of_defaults_without_being_marked_explicit(self):
        self.assertEqual(self.build().extra, {})
        self.assertEqual(self.build().as_of, dt.date(2026, 12, 31))

    def test_a_sent_as_of_is_marked_explicit(self):
        context = self.build(as_of='2026-01-02')

        self.assertTrue(context.extra[AS_OF_EXPLICIT])
        self.assertEqual(
            Decimal(get_provider(POSITION)(context).build()['assets']), Decimal('1000.00'))

    def test_the_provider_answers_a_built_context(self):
        performance = get_provider(PERFORMANCE)(self.build(fy='current')).run()

        self.assertEqual(Decimal(performance['data']['profit']), Decimal('300.00'))
        self.assertEqual(performance['meta']['filters_applied']['fy'], 'current')


# ══════════════════════════════════════════════════════════════════════════
# party balances


class SupplierLiabilityTest(LedgerTestBase):

    def test_it_refuses_rather_than_reporting_zero_without_a_control_account(self):
        data = self.parties()

        self.assertFalse(data['available'])
        self.assertIn('grni_ap_account', data['reason'])
        self.assertEqual(data['rows'], [])
        self.assertIsNone(data['total'])

    def test_the_total_is_the_balance_sheets_payables(self):
        """Every row, the advance and the untagged remainder: the control account, exactly."""
        self.suppliers()

        data = self.parties()
        parts = (sum(Decimal(row['value']) for row in data['rows'])
                 + Decimal(data['contrary_total']) + Decimal(data['untagged_amount']))

        self.assertEqual(Decimal(data['total']), Decimal('1350.00'))
        self.assertEqual(parts, Decimal('1350.00'))
        self.assertEqual(data['total'], self.position()['liabilities'])

    def test_the_largest_supplier_is_named_with_its_share(self):
        self.suppliers()

        data = self.parties()

        self.assertEqual(data['top']['label'], 'Acme Ltd')
        self.assertEqual(Decimal(data['top']['value']), Decimal('900.00'))
        self.assertAlmostEqual(data['top']['share'], 900 / 1350 * 100)
        self.assertEqual([row['label'] for row in data['rows']], ['Acme Ltd', 'Beta Traders'])
        self.assertAlmostEqual(data['concentration_top3_share'], 1300 / 1350 * 100)
        self.assertEqual(data['party_count'], 3)
        self.assertEqual(data['meaning'], 'owed_to_party')
        self.assertEqual(data['basis_kind'], 'control_account')
        self.assertIn('21 Payables', data['basis'])

    def test_an_advance_is_listed_apart_not_ranked_as_a_small_liability(self):
        self.suppliers()

        data = self.parties()

        self.assertNotIn('Gamma Steel', [row['label'] for row in data['rows']])
        self.assertEqual([row['label'] for row in data['contrary_rows']], ['Gamma Steel'])
        self.assertEqual(Decimal(data['contrary_total']), Decimal('-150.00'))
        self.assertEqual(data['contrary_count'], 1)

    def test_the_untagged_balance_is_reported_not_ranked(self):
        self.suppliers()

        data = self.parties()

        self.assertEqual(Decimal(data['untagged_amount']), Decimal('200.00'))
        self.assertAlmostEqual(data['untagged_share'], 200 / 1350 * 100)
        self.assertFalse(any(row['untagged'] for row in data['rows']))

    def test_equal_balances_keep_a_fixed_order(self):
        self.ap_config()
        for index, name in enumerate(('Zeta Co', 'Alpha Co', 'Mid Co')):
            self.tagged(f'GJ-2026-00008{index}', dt.date(2026, 2, 1), self.payable,
                        '0', '100', self.rent, self.party(name))

        labels = [row['label'] for row in self.parties()['rows']]

        self.assertEqual(labels, ['Alpha Co', 'Mid Co', 'Zeta Co'])

    def test_accounts_beneath_the_control_account_are_included(self):
        self.suppliers()
        trade = self._account('211', 'Trade payables', 'EQUITY & LIABILITIES',
                              parent=self.payable)
        self.tagged('GJ-2026-000075', dt.date(2026, 3, 1), trade, '0', '60',
                    self.rent, self.beta)

        data = self.parties()

        self.assertEqual(Decimal(data['total']), Decimal('1410.00'))
        self.assertEqual(data['account_count'], 2)
        self.assertEqual(Decimal(data['rows'][1]['value']), Decimal('460.00'))

    def test_the_date_bounds_the_balances(self):
        self.suppliers()

        data = self.parties(as_of=dt.date(2026, 1, 31))

        self.assertEqual(Decimal(data['total']), Decimal('200.00'))
        self.assertEqual(data['rows'], [])
        self.assertIsNone(data['top'])

    def test_a_named_fiscal_year_means_as_at_its_last_day(self):
        self.suppliers()
        self.prior_year()

        data = self.parties(extra={'fy': 'previous'})

        self.assertEqual(data['as_of'], '2025-12-31')
        self.assertEqual(Decimal(data['total']), Decimal('0.00'))

        missing = self.parties(extra={'fy': '2019'})
        self.assertFalse(missing['available'])

    def test_an_unknown_kind_of_party_is_a_400(self):
        with self.assertRaises(BadParameter):
            self.parties(extra={'entity_type': 'landlord'})

    def test_bills_posted_to_another_account_are_counted_as_a_caveat(self):
        """
        No bill exists on this fixture, so the query is exercised for its
        shape -- every lookup in it resolves -- and the merge for its content.
        """
        self.suppliers()

        clean = self.parties()
        self.assertEqual(clean['excluded_bill_count'], 0)
        self.assertEqual(clean['excluded_ap_accounts'], [])

        found = {'excluded_bill_count': 3, 'excluded_ap_accounts': [
            {'code': '29', 'name': 'Other creditors', 'bill_count': 3}]}
        with mock.patch.object(
                PartyBalancesProvider, '_bills_posted_elsewhere', return_value=found):
            data = self.parties()

        self.assertEqual(data['excluded_bill_count'], 3)
        self.assertEqual(data['excluded_ap_accounts'][0]['code'], '29')


class GoodsReceivedNotInvoicedTest(LedgerTestBase):

    def setUp(self):
        self.inventory = self._account('13', 'Inventory', 'ASSET', parent=self.assets)
        self.clearing = self._account('22', 'GR-IR clearing', 'EQUITY & LIABILITIES',
                                      parent=self.liabilities)

    def receive(self, doc_no, amount, party):
        self.tagged(doc_no, dt.date(2026, 3, 1), self.clearing, '0', amount,
                    self.inventory, party)

    def test_it_is_left_out_unless_asked_for(self):
        self.ap_config(default_ap_account=self.clearing)
        self.suppliers_without_config()
        self.receive('GJ-2026-000090', '300', self.acme)

        data = self.parties()

        self.assertNotIn('grir_total', data)
        self.assertNotIn('grir', data['rows'][0])
        self.assertEqual(Decimal(data['total']), Decimal('1350.00'))

    def test_it_sits_beside_the_payable_and_never_in_the_headline(self):
        self.ap_config(default_ap_account=self.clearing)
        self.suppliers_without_config()
        self.receive('GJ-2026-000090', '300', self.acme)
        newcomer = self.party('Delta Cement')
        self.receive('GJ-2026-000091', '80', newcomer)

        data = self.parties(extra={'include_grir': 'true'})

        self.assertTrue(data['grir_available'])
        self.assertEqual(Decimal(data['total']), Decimal('1350.00'))
        self.assertEqual(Decimal(data['grir_total']), Decimal('380.00'))
        by_label = {row['label']: row for row in data['rows']}
        self.assertEqual(Decimal(by_label['Acme Ltd']['grir']), Decimal('300.00'))
        self.assertEqual(Decimal(by_label['Beta Traders']['grir']), Decimal('0.00'))
        self.assertEqual(
            [(row['label'], Decimal(row['grir'])) for row in data['grir_only_rows']],
            [('Delta Cement', Decimal('80.00'))])

    def test_one_account_doing_both_jobs_has_no_separate_accrual(self):
        self.ap_config(default_ap_account=self.payable)
        self.suppliers_without_config()

        data = self.parties(extra={'include_grir': 'true'})

        self.assertFalse(data['grir_available'])
        self.assertNotIn('grir_total', data)

    def suppliers_without_config(self):
        with mock.patch.object(LedgerTestBase, 'ap_config'):
            self.suppliers()


class OnePartyTest(LedgerTestBase):

    def setUp(self):
        self.suppliers()

    def test_a_code_names_one_supplier(self):
        data = self.parties(extra={'party': 'sup-002'})

        self.assertEqual(data['party']['name'], 'Beta Traders')
        self.assertEqual(Decimal(data['party_balance']), Decimal('400.00'))
        self.assertEqual(data['party_rank'], 2)
        self.assertEqual(len(data['rows']), 1)
        # Still the whole control account, so the share means something.
        self.assertEqual(Decimal(data['total']), Decimal('1350.00'))

    def test_part_of_a_name_is_enough_when_it_is_unambiguous(self):
        data = self.parties(extra={'party': 'acme'})

        self.assertEqual(data['party']['code'], 'SUP-001')
        self.assertEqual(data['party_rank'], 1)

    def test_several_matches_are_offered_not_chosen_between(self):
        self.party('Acme Logistics', code='SUP-009')

        data = self.parties(extra={'party': 'acme'})

        self.assertFalse(data['available'])
        self.assertTrue(data['ambiguous'])
        self.assertEqual(
            [entry['name'] for entry in data['candidates']],
            ['Acme Logistics', 'Acme Ltd'])
        self.assertEqual(data['rows'], [])

    def test_an_exact_code_beats_names_that_merely_contain_it(self):
        self.party('SUP-001 Holdings')

        data = self.parties(extra={'party': 'SUP-001'})

        self.assertEqual(data['party']['name'], 'Acme Ltd')

    def test_nobody_by_that_name(self):
        data = self.parties(extra={'party': 'nonesuch'})

        self.assertFalse(data['available'])
        self.assertTrue(data['not_found'])

    def test_a_supplier_owed_nothing_is_zero_not_missing(self):
        self.party('Quiet Supplies', code='SUP-050')

        data = self.parties(extra={'party': 'quiet'})

        self.assertTrue(data['available'])
        self.assertEqual(Decimal(data['party_balance']), Decimal('0.00'))
        self.assertIsNone(data['party_rank'])
        self.assertEqual(data['rows'], [])

    def test_a_supplier_in_advance_reads_negative_and_unranked(self):
        data = self.parties(extra={'party': 'gamma'})

        self.assertEqual(Decimal(data['party_balance']), Decimal('-150.00'))
        self.assertIsNone(data['party_rank'])

    def test_a_customer_is_not_found_among_suppliers(self):
        self.party('Northern Contracting', entity_type=SubsidiaryEntityType.CUSTOMER)

        data = self.parties(extra={'party': 'northern'})

        self.assertTrue(data['not_found'])


class OtherPartiesTest(LedgerTestBase):

    def test_customers_are_read_off_the_receivables_control_account(self):
        TreasuryAccountingConfig.objects.create(
            company=self.company, default_ar_control=self.receivable)
        customer = self.party(
            'Northern Contracting', entity_type=SubsidiaryEntityType.CUSTOMER)
        self.tagged('GJ-2026-000100', dt.date(2026, 3, 1), self.receivable,
                    '300', '0', self.sales, customer)

        data = self.parties(extra={'entity_type': 'customer'})

        self.assertEqual(data['meaning'], 'owed_by_party')
        self.assertEqual(Decimal(data['total']), Decimal('800.00'))
        self.assertEqual(data['top']['label'], 'Northern Contracting')
        self.assertEqual(Decimal(data['untagged_amount']), Decimal('500.00'))
        self.assertNotIn('excluded_bill_count', data)

    def test_customers_need_their_own_control_account(self):
        self.ap_config()

        data = self.parties(extra={'entity_type': 'CUSTOMER'})

        self.assertFalse(data['available'])
        self.assertIn('default_ar_control', data['reason'])

    def test_an_employee_is_netted_across_the_accounts_they_are_tagged_on(self):
        """
        An advance of 100 (an asset) and 250 of salary payable (a liability).
        Added on their presentation signs that is 350 of nothing in particular;
        what the company owes this person is 150.
        """
        employee = self.party('R. Karim', entity_type=SubsidiaryEntityType.EMPLOYEE)
        self.tagged('GJ-2026-000101', dt.date(2026, 3, 1), self.receivable,
                    '100', '0', self.bank, employee)
        self.tagged('GJ-2026-000102', dt.date(2026, 3, 2), self.payable,
                    '0', '250', self.rent, employee)

        data = self.parties(extra={'entity_type': 'employee'})

        self.assertEqual(data['basis_kind'], 'tagged_lines')
        self.assertEqual(Decimal(data['top']['value']), Decimal('150.00'))
        self.assertEqual(Decimal(data['total']), Decimal('150.00'))
        self.assertEqual(Decimal(data['untagged_amount']), Decimal('0.00'))
        self.assertEqual(data['control_accounts'], [])

    def test_tagged_lines_ignore_parties_of_another_kind(self):
        self.suppliers()

        data = self.parties(extra={'entity_type': 'employee'})

        self.assertTrue(data['available'])
        self.assertEqual(data['rows'], [])
        self.assertEqual(data['party_count'], 0)


class PartyChartScopeTest(LedgerTestBase):

    def test_a_chart_without_the_control_account_says_so(self):
        self.suppliers()
        self.branch_chart()

        data = self.parties(extra={'coa_entity': 'dhaka'})

        self.assertFalse(data['available'])
        self.assertIn('Dhaka Branch', data['reason'])

    def test_an_entity_charts_own_copy_of_the_control_account_is_read(self):
        self.suppliers()
        self.branch_chart()
        copy = self._account('29', 'Branch Payables', 'EQUITY & LIABILITIES')
        expense = self._account('49', 'Branch Rent', 'EXPENDITURE')
        Account.objects.filter(pk__in=[copy.pk, expense.pk]).update(
            coa_entity_name='Dhaka Branch', **BRANCH)
        Account.objects.filter(pk=copy.pk).update(mother_account=self.payable)
        entry = self.tagged('GJ-2026-000110', dt.date(2026, 3, 1), copy, '0', '70',
                            expense, self.acme)
        JournalEntry.objects.filter(pk=entry.pk).update(**BRANCH)

        branch = self.parties(extra={'coa_entity': 'dhaka'})
        mother = self.parties()

        self.assertEqual(Decimal(branch['total']), Decimal('70.00'))
        self.assertEqual(branch['top']['label'], 'Acme Ltd')
        self.assertEqual(Decimal(mother['total']), Decimal('1350.00'))


# ══════════════════════════════════════════════════════════════════════════
# one account


class AccountMatchTest(LedgerTestBase):

    def test_the_account_is_required(self):
        with self.assertRaises(BadParameter):
            self.provider(ACCOUNT_BALANCE).build()

    def test_an_exact_code_wins_over_the_codes_it_prefixes(self):
        data = self.account('1')

        self.assertEqual(data['account']['name'], 'Assets')
        self.assertEqual(data['matched_by'], 'code')

    def test_an_exact_name_wins_over_names_that_contain_it(self):
        self._account('14', 'Bank deposits', 'ASSET', parent=self.assets)

        data = self.account('bank')

        self.assertEqual(data['account']['code'], '11')
        self.assertEqual(data['matched_by'], 'name')

    def test_part_of_a_name_is_enough_when_it_is_unambiguous(self):
        data = self.account('receiv')

        self.assertEqual(data['account']['code'], '12')
        self.assertEqual(data['account']['path'], 'Assets / Receivables')

    def test_several_matches_are_offered_not_chosen_between(self):
        data = self.account('ables')

        self.assertFalse(data['available'])
        self.assertTrue(data['ambiguous'])
        self.assertEqual(data['candidate_count'], 2)
        self.assertEqual(
            [entry['name'] for entry in data['candidates']], ['Receivables', 'Payables'])
        self.assertNotIn('closing', data)

    def test_a_head_and_the_accounts_under_it_mean_the_head(self):
        self._account('211', 'Trade payables', 'EQUITY & LIABILITIES', parent=self.payable)

        data = self.account('payab')

        self.assertTrue(data['available'])
        self.assertEqual(data['account']['code'], '21')

    def test_a_code_prefix_shared_by_siblings_is_ambiguous(self):
        self._account('510', 'Plant', 'ASSET')
        self._account('520', 'Vehicles', 'ASSET')

        data = self.account('5')

        self.assertTrue(data['ambiguous'])
        self.assertEqual(
            [entry['code'] for entry in data['candidates']], ['510', '520'])
        self.assertEqual(self.account('51')['account']['name'], 'Plant')

    def test_no_such_account(self):
        data = self.account('goodwill')

        self.assertFalse(data['available'])
        self.assertTrue(data['not_found'])
        self.assertIn('Mother COA', data['reason'])

    def test_an_account_is_looked_for_in_the_chart_that_was_named(self):
        self.branch_chart()

        self.assertTrue(self.account('19')['not_found'])
        found = self.account('19', extra={'coa_entity': 'dhaka'})
        self.assertEqual(Decimal(found['closing']), Decimal('700.00'))


class AccountBalanceTest(LedgerTestBase):

    def test_a_posting_account_over_the_year(self):
        data = self.account('11')

        self.assertEqual(Decimal(data['opening']), Decimal('0.00'))
        self.assertEqual(Decimal(data['debit']), Decimal('1000.00'))
        self.assertEqual(Decimal(data['credit']), Decimal('0.00'))
        self.assertEqual(Decimal(data['closing']), Decimal('1000.00'))
        self.assertEqual(data['normal_side'], 'DEBIT')
        self.assertFalse(data['contrary'])
        self.assertEqual(data['statement'], 'balance_sheet')
        self.assertEqual(data['children'], [])
        self.assertTrue(data['fiscal_year'].startswith('FY2026'))

    def test_a_head_rolls_up_what_is_beneath_it(self):
        data = self.account('1')

        self.assertEqual(Decimal(data['closing']), Decimal('1500.00'))
        self.assertEqual(Decimal(data['debit']), Decimal('1500.00'))
        self.assertEqual(data['child_count'], 2)
        self.assertEqual(
            [(child['name'], Decimal(child['closing'])) for child in data['children']],
            [('Bank', Decimal('1000.00')), ('Receivables', Decimal('500.00'))])
        self.assertAlmostEqual(data['children'][0]['share'], 1000 / 1500 * 100)

    def test_a_liability_reads_positive_on_its_own_side(self):
        data = self.account('21')

        self.assertEqual(Decimal(data['closing']), Decimal('200.00'))
        self.assertEqual(Decimal(data['credit']), Decimal('200.00'))
        self.assertEqual(data['normal_side'], 'CREDIT')
        self.assertFalse(data['contrary'])

    def test_opening_is_strictly_before_and_closing_is_inclusive(self):
        """10 January carries the 500 sale: it is movement on the 10th, opening on the 11th."""
        on_the_day = self.account(
            '1', date_from=dt.date(2026, 1, 10), date_to=dt.date(2026, 1, 10))
        self.assertEqual(Decimal(on_the_day['opening']), Decimal('1000.00'))
        self.assertEqual(Decimal(on_the_day['debit']), Decimal('500.00'))
        self.assertEqual(Decimal(on_the_day['closing']), Decimal('1500.00'))

        day_after = self.account(
            '1', date_from=dt.date(2026, 1, 11), date_to=dt.date(2026, 1, 31))
        self.assertEqual(Decimal(day_after['opening']), Decimal('1500.00'))
        self.assertEqual(Decimal(day_after['debit']), Decimal('0.00'))
        self.assertEqual(Decimal(day_after['movement']), Decimal('0.00'))

    def test_last_years_closing_is_this_years_opening(self):
        self.prior_year()

        previous = self.account('11', extra={'fy': 'previous'})
        current = self.account('11')

        self.assertEqual(Decimal(previous['debit']), Decimal('300.00'))
        self.assertEqual(Decimal(previous['credit']), Decimal('100.00'))
        self.assertEqual(Decimal(previous['closing']), Decimal('200.00'))
        self.assertEqual(previous['as_of'], '2025-12-31')
        self.assertEqual(current['opening'], previous['closing'])
        self.assertEqual(Decimal(current['closing']), Decimal('1200.00'))

    def test_an_explicit_date_closes_the_account_on_that_day(self):
        data = self.account('1', as_of=dt.date(2026, 1, 2))

        self.assertEqual(data['as_of'], '2026-01-02')
        self.assertEqual(data['window']['from'], '2026-01-01')
        self.assertEqual(Decimal(data['closing']), Decimal('1000.00'))

    def test_an_overdrawn_account_is_flagged_contrary(self):
        self._voucher('GJ-2026-000120', dt.date(2026, 2, 1),
                      [(self.rent, '4000', '0'), (self.bank, '0', '4000')])

        data = self.account('11')

        self.assertEqual(Decimal(data['closing']), Decimal('-3000.00'))
        self.assertTrue(data['contrary'])

    def test_an_expense_account_is_marked_as_a_movement_figure(self):
        self.prior_year()

        data = self.account('rent')

        self.assertEqual(data['statement'], 'profit_loss')
        self.assertEqual(Decimal(data['movement']), Decimal('200.00'))
        # Cumulative since the ledger opened, which is why `movement` is the
        # figure to quote for this kind of account.
        self.assertEqual(Decimal(data['closing']), Decimal('300.00'))

    def test_a_company_with_no_fiscal_year_gets_the_balance_since_inception(self):
        data = self.account('9', companies=(self.other_company.id,))

        self.assertTrue(data['not_found'])

        Account.objects.create(
            company=self.other_company, code='9', name='Foreign Cash', account_type='ASSET',
            normal_balance='DEBIT', created_by_user_type='SYSTEM',
            updated_by_user_type='SYSTEM')
        data = self.account('9', companies=(self.other_company.id,))

        self.assertTrue(data['available'])
        self.assertIsNone(data['window']['from'])
        self.assertEqual(Decimal(data['closing']), Decimal('0.00'))
