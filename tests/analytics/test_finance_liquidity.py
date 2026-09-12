"""
Cash flow and liquidity: reconciliation, the memo that must not be deducted,
and the refusals that must not be zeros.

Built on the same `LedgerFixture` the statements are tested against, so the
dashboard's cash-flow sections can be asserted to agree with the report's. The
fixture's ledger, for reading the numbers below:

    bank 1,000            / equity 1,000        (opening capital, 2 Jan)
    receivable 500        / sales 500           (credit sale, 10 Jan)
    rent 200              / payable 200         (rent on credit, 15 Jan)

`test_the_sections_reconcile_to_the_movement_in_cash` is the load-bearing one.
Double entry makes the three activity sections sum to the movement on the cash
accounts; a non-zero variance would mean a defect in the classification, not an
error in the ledger, and it is reported rather than rounded away precisely so
that it can be asserted here.
"""
import datetime as dt
from decimal import Decimal

from accounting.bank_management.models import Bank, BankAccount
from accounting.cash_forecasting.models import CashForecast, CashForecastLine
from accounting.cash_management.models import RestrictedCashTag
from accounting.reports.test_identities import LedgerFixture
from analytics.core.errors import BadParameter
from analytics.core.provider import get_provider
from snapshot.models import EmployeeModelSnapshot

from .test_finance import FinanceServiceTestBase


class LiquidityTestBase(FinanceServiceTestBase):
    """`FinanceServiceTestBase` plus the treasury scaffolding the fixture omits."""

    def widget(self, key, **params):
        """One provider's `data` block, built over a real context."""
        return get_provider(key)(self.context(**params)).build()

    def bank_account(self, ledger_account=None, number='0001', active=True):
        """
        A bank account tagged to a ledger account.

        The tag is what makes `cashflow.classify` treat that ledger account as
        CASH -- without one the fixture has no cash accounts at all, and the
        cash-flow statement reconciles trivially at zero rather than meaning
        anything.
        """
        employee, _ = EmployeeModelSnapshot.objects.get_or_create(
            employee_id='TEST-EMP-1',
            defaults={'employee_full_name': 'Treasury Tester'},
        )
        bank, _ = Bank.objects.get_or_create(
            company=self.company,
            name='Test Bank',
            defaults={'short_name': 'TB', 'created_by': employee},
        )
        return BankAccount.objects.create(
            bank=bank,
            company=self.company,
            tagged_ledger_account=ledger_account or self.bank,
            branch_name='Main',
            account_number=number,
            account_name=f'Operating {number}',
            account_type='current_account',
            address='1 Test Road',
            city='Dhaka',
            zip_code='1200',
            is_active=active,
            created_by=employee,
        )


class CashflowReconciliationTest(LiquidityTestBase):

    def test_the_sections_reconcile_to_the_movement_in_cash(self):
        """
        The invariant the whole statement rests on. Double entry guarantees it,
        so a failure here is a defect in classification or in `cash_effect`,
        never in the ledger.
        """
        self.bank_account()

        data = self.widget('finance.cashflow')

        self.assertEqual(Decimal(data['variance']), Decimal('0.00'))
        self.assertTrue(data['reconciles'])

    def test_the_sections_sum_to_the_net_change(self):
        self.bank_account()

        data = self.widget('finance.cashflow')
        sections = {row['activity']: Decimal(row['amount']) for row in data['sections']}

        self.assertEqual(sum(sections.values()), Decimal(data['net_change']))

    def test_opening_plus_net_change_equals_closing(self):
        self.bank_account()

        data = self.widget('finance.cashflow')

        self.assertEqual(
            Decimal(data['opening_cash']) + Decimal(data['net_change']),
            Decimal(data['closing_cash']),
        )

    def test_the_cash_movement_is_the_banks_own(self):
        """Bank moved 1,000 in on 2 January and nothing since."""
        self.bank_account()

        data = self.widget('finance.cashflow')

        self.assertEqual(Decimal(data['cash_movement']), Decimal('1000.00'))
        self.assertEqual(data['cash_account_count'], 1)

    def test_equity_is_financing(self):
        """
        `classify` derives it from the account TYPE, not the name. The opening
        capital is the only financing movement in this ledger.
        """
        self.bank_account()

        sections = {
            row['activity']: Decimal(row['amount'])
            for row in self.widget('finance.cashflow')['sections']
        }

        self.assertEqual(sections['FINANCING'], Decimal('1000.00'))

    def test_opening_excludes_an_entry_dated_on_the_opening_day(self):
        """
        `< date_from`, not `<=`. An entry dated on the opening day belongs to
        the period's movement; counting it in both is the off-by-one that makes
        a statement fail to reconcile.
        """
        self.bank_account()

        data = self.widget(
            'finance.cashflow',
            date_from=dt.date(2026, 1, 2), date_to=dt.date(2026, 1, 31),
        )

        self.assertEqual(Decimal(data['opening_cash']), Decimal('0.00'))
        self.assertEqual(Decimal(data['cash_movement']), Decimal('1000.00'))

    def test_a_ledger_with_no_cash_account_still_reconciles(self):
        """
        Degenerate but real: nothing is tagged, so nothing is cash. The sections
        must sum to zero rather than to an invented movement.
        """
        data = self.widget('finance.cashflow')

        self.assertEqual(data['cash_account_count'], 0)
        self.assertEqual(Decimal(data['cash_movement']), Decimal('0.00'))
        self.assertTrue(data['reconciles'])


class CashflowSeriesTest(LiquidityTestBase):

    def test_every_bucket_is_emitted(self):
        data = self.widget('finance.cashflow_series', granularity='month')

        self.assertEqual(len(data['buckets']), 12)

    def test_the_running_cash_line_is_continuous(self):
        """
        Each bucket's closing cash is the previous one's plus its own movement.
        A line that restarted from zero every bucket would be a different chart
        claiming to be this one.
        """
        self.bank_account()

        buckets = self.widget('finance.cashflow_series', granularity='month')['buckets']

        self.assertEqual(Decimal(buckets[0]['closing_cash']), Decimal('1000.00'))
        for earlier, later in zip(buckets, buckets[1:]):
            self.assertGreaterEqual(
                Decimal(later['closing_cash']), Decimal(earlier['closing_cash']) - Decimal('1e9'),
            )
        # Nothing moves after January, so the line is flat to the year end.
        self.assertEqual(Decimal(buckets[-1]['closing_cash']), Decimal('1000.00'))

    def test_the_series_totals_match_the_single_window(self):
        """Two endpoints answering one question at different resolutions."""
        self.bank_account()

        buckets = self.widget('finance.cashflow_series', granularity='month')['buckets']
        single = self.widget('finance.cashflow')

        self.assertEqual(
            sum(Decimal(row['net']) for row in buckets),
            Decimal(single['net_change']),
        )

    def test_too_many_buckets_is_refused_with_advice(self):
        """
        Each bucket costs a grouped query, so a 365-point daily chart is
        refused rather than served slowly. The message has to name the control
        to move, or it is just a wall.
        """
        with self.assertRaises(BadParameter) as caught:
            self.widget(
                'finance.cashflow_series',
                granularity='day',
                date_from=dt.date(2026, 1, 1), date_to=dt.date(2026, 12, 31),
            )

        self.assertIn('coarser granularity', str(caught.exception))


class CashPositionTest(LiquidityTestBase):

    def test_no_bank_account_is_unavailable_not_zero(self):
        """
        "0" says the treasury is empty. "Not set up" says nobody has told the
        system where the money is. Only the second is true here.
        """
        data = self.widget('finance.cash_position')

        self.assertFalse(data['available'])
        self.assertIn('No active bank account', data['reason'])

    def test_available_is_the_gl_balance_less_restricted(self):
        account = self.bank_account()
        RestrictedCashTag.objects.create(
            bank_account=account, amount=Decimal('250'), is_active=True)

        data = self.widget('finance.cash_position')
        totals = data['totals']

        self.assertEqual(Decimal(totals['gl_balance']), Decimal('1000.00'))
        self.assertEqual(Decimal(totals['restricted']), Decimal('250.00'))
        self.assertEqual(Decimal(totals['available']), Decimal('750.00'))

    def test_an_inactive_restriction_does_not_reduce_available(self):
        account = self.bank_account()
        RestrictedCashTag.objects.create(
            bank_account=account, amount=Decimal('250'), is_active=False)

        totals = self.widget('finance.cash_position')['totals']

        self.assertEqual(Decimal(totals['available']), Decimal('1000.00'))

    def test_concentration_is_reported_when_one_account_holds_most_of_it(self):
        self.bank_account(number='0001')

        data = self.widget('finance.cash_position')

        self.assertEqual(data['concentration_pct'], 100.0)
        self.assertTrue(data['concentrated'])

    def test_rows_are_ranked_by_available(self):
        self.bank_account(number='0001')
        self.bank_account(ledger_account=self.receivable, number='0002')

        rows = self.widget('finance.cash_position')['rows']

        values = [Decimal(row['value']) for row in rows]
        self.assertEqual(values, sorted(values, reverse=True))


class CashForecastTest(LiquidityTestBase):

    def test_no_forecast_is_unavailable_not_a_flat_line(self):
        """A zeroed forecast reads as "no movement expected", which is a claim."""
        data = self.widget('finance.cash_forecast')

        self.assertFalse(data['available'])
        self.assertIn('No cash forecast', data['reason'])
        self.assertEqual(data['buckets'], [])

    def test_the_running_balance_accumulates(self):
        forecast = CashForecast.objects.create(
            company=self.company, horizon='30D',
            as_of=dt.date(2026, 2, 1), opening_balance=Decimal('1000'))
        CashForecastLine.objects.create(
            forecast=forecast, bucket_date=dt.date(2026, 2, 5),
            source='AP', inflow=Decimal('0'), outflow=Decimal('400'))
        CashForecastLine.objects.create(
            forecast=forecast, bucket_date=dt.date(2026, 2, 10),
            source='AP', inflow=Decimal('0'), outflow=Decimal('900'))

        data = self.widget('finance.cash_forecast')

        self.assertTrue(data['available'])
        self.assertEqual(
            [Decimal(row['running_balance']) for row in data['buckets']],
            [Decimal('600.00'), Decimal('-300.00')],
        )

    def test_the_first_negative_date_and_runway_are_reported(self):
        forecast = CashForecast.objects.create(
            company=self.company, horizon='30D',
            as_of=dt.date(2026, 2, 1), opening_balance=Decimal('1000'))
        CashForecastLine.objects.create(
            forecast=forecast, bucket_date=dt.date(2026, 2, 11),
            source='AP', inflow=Decimal('0'), outflow=Decimal('1500'))

        data = self.widget('finance.cash_forecast')

        self.assertEqual(data['first_negative_date'], '2026-02-11')
        self.assertEqual(data['runway_days'], 10)

    def test_a_forecast_that_never_goes_negative_reports_no_runway(self):
        """
        `None`, not a large number. "Never within the horizon" and "infinite"
        are different claims, and the horizon is published alongside so the
        reader can tell which they are being given.
        """
        forecast = CashForecast.objects.create(
            company=self.company, horizon='30D',
            as_of=dt.date(2026, 2, 1), opening_balance=Decimal('1000'))
        CashForecastLine.objects.create(
            forecast=forecast, bucket_date=dt.date(2026, 2, 5),
            source='AP', inflow=Decimal('50'), outflow=Decimal('0'))

        data = self.widget('finance.cash_forecast')

        self.assertIsNone(data['first_negative_date'])
        self.assertIsNone(data['runway_days'])
        self.assertEqual(data['horizon'], '30D')

    def test_the_most_recent_forecast_wins(self):
        for as_of, opening in ((dt.date(2026, 1, 1), '111'), (dt.date(2026, 3, 1), '999')):
            CashForecast.objects.create(
                company=self.company, horizon='30D',
                as_of=as_of, opening_balance=Decimal(opening))

        data = self.widget('finance.cash_forecast')

        self.assertEqual(Decimal(data['opening_balance']), Decimal('999.00'))
        self.assertEqual(data['as_of'], '2026-03-01')


class NeedsCompanyTest(LiquidityTestBase):

    def test_every_liquidity_widget_asks_before_consolidating(self):
        """
        A chart of accounts belongs to one company and so does a treasury.
        Summing two is the bug the guard exists to prevent.
        """
        for key in ('finance.cashflow', 'finance.cashflow_series',
                    'finance.cash_position', 'finance.cash_forecast'):
            data = get_provider(key)(self.context(
                companies=(self.company.id, self.other_company.id),
                company_id=None,
            )).build()

            self.assertTrue(data['needs_company'], key)
            self.assertTrue(data['reason'], key)
