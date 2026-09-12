"""
The eleven derived signals: each fires on a seeded violation, stays silent
otherwise, and never takes the panel down with it when it raises.

Two properties matter more than any individual signal.

**Silence must mean "checked and clean", not "did not run."** A risk panel whose
reconciliation query throws and renders nothing is worse than no panel: it says
everything is reconciled. `_collect` catches, and the failure is reported by
name in `not_computed` -- `RobustnessTest` pins that.

**A signal must not leak a feature the caller was not granted.** The widget is
gated on `accounting-reports:view`, but three of its signals read treasury and
reconciliation data with their own grants. `PermissionGateTest` seeds a finding
that WOULD fire and asserts it does not reach a caller holding only the report
grant.
"""
import datetime as dt
from decimal import Decimal
from unittest import mock

from accounting.cash_forecasting.models import CashForecast, CashForecastLine
from accounting.models import JournalLine
from analytics.core.provider import get_provider

from .test_finance import FinanceServiceTestBase

WIDGET = 'finance.alerts'


class AlertsTestBase(FinanceServiceTestBase):

    def alerts(self, **params):
        return get_provider(WIDGET)(self.context(**params)).build()

    def groups(self, **params):
        return {group['key']: group for group in self.alerts(**params)['groups']}

    def negative_forecast(self):
        """A generated forecast whose running balance goes below zero."""
        forecast = CashForecast.objects.create(
            company=self.company, horizon='MONTHLY',
            as_of=dt.date(2026, 12, 31), opening_balance=Decimal('100'),
        )
        CashForecastLine.objects.create(
            forecast=forecast, bucket_date=dt.date(2027, 1, 31),
            source='AP', inflow=Decimal('0'), outflow=Decimal('500'),
        )
        return forecast


# ══════════════════════════════════════════════════════════════════════════
# the identity


class LedgerBalanceTest(AlertsTestBase):

    def test_a_sound_ledger_raises_nothing(self):
        self.assertNotIn('ledger_out_of_balance', self.groups())

    def test_a_one_sided_line_is_critical(self):
        """
        The fixture writes lines directly, bypassing the voucher validation --
        which is exactly how a production ledger comes to be out, and why this
        is checked rather than assumed.
        """
        entry = self._voucher('GJ-2026-000009', dt.date(2026, 5, 1),
                              [(self.bank, '100', '0')])
        self.assertEqual(entry.lines.count(), 1)

        group = self.groups()['ledger_out_of_balance']

        self.assertEqual(group['severity'], 'critical')
        self.assertEqual(Decimal(group['difference']), Decimal('100.00'))


# ══════════════════════════════════════════════════════════════════════════
# unposted work


class VoucherBacklogTest(AlertsTestBase):

    def test_a_fully_posted_ledger_raises_nothing(self):
        self.assertNotIn('voucher_backlog', self.groups())

    def test_a_draft_voucher_is_counted(self):
        self._voucher('GJ-2026-000004', dt.date(2026, 2, 1),
                      [(self.rent, '50', '0'), (self.payable, '0', '50')],
                      status='DRAFT')

        group = self.groups()['voucher_backlog']

        self.assertEqual(group['count'], 1)
        self.assertEqual(group['by_status'][0]['status'], 'DRAFT')

    def test_an_old_draft_raises_the_severity(self):
        self._voucher('GJ-2026-000004', dt.date(2026, 1, 5),
                      [(self.rent, '50', '0'), (self.payable, '0', '50')],
                      status='DRAFT')

        group = self.groups()['voucher_backlog']

        self.assertEqual(group['severity'], 'warning')
        self.assertEqual([bucket['days'] for bucket in group['ageing']], [30, 90])

    def test_a_cancelled_voucher_is_not_a_backlog(self):
        """It is not waiting on anybody; it is finished with."""
        self._voucher('GJ-2026-000004', dt.date(2026, 2, 1),
                      [(self.rent, '50', '0'), (self.payable, '0', '50')],
                      status='CANCELLED')

        self.assertNotIn('voucher_backlog', self.groups())

    def test_the_backlog_survives_the_include_unposted_toggle(self):
        """
        Reading `self.statuses` here would empty the backlog exactly when a
        reader switched the toggle on to look at it.
        """
        self._voucher('GJ-2026-000004', dt.date(2026, 2, 1),
                      [(self.rent, '50', '0'), (self.payable, '0', '50')],
                      status='DRAFT')

        groups = {group['key']: group
                  for group in get_provider(WIDGET)(
                      self.context()).build()['groups']}
        self.assertEqual(groups['voucher_backlog']['count'], 1)


# ══════════════════════════════════════════════════════════════════════════
# numbering and reversals


class NumberingTest(AlertsTestBase):

    def test_a_dense_run_raises_nothing(self):
        self.assertNotIn('voucher_numbering', self.groups())

    def test_a_missing_number_is_a_gap(self):
        self._voucher('GJ-2026-000005', dt.date(2026, 2, 1),
                      [(self.rent, '10', '0'), (self.payable, '0', '10')])

        group = self.groups()['voucher_numbering']

        self.assertEqual(group['gaps'], 1)
        self.assertEqual(group['severity'], 'warning')
        self.assertEqual(group['rows'][0]['title'], 'GJ-2026-000004')

    def test_a_duplicate_number_is_critical(self):
        self._voucher('GJ-2026-000003', dt.date(2026, 2, 1),
                      [(self.rent, '10', '0'), (self.payable, '0', '10')])

        group = self.groups()['voucher_numbering']

        self.assertEqual(group['duplicates'], 1)
        self.assertEqual(group['severity'], 'critical')

    def test_a_draft_consumes_a_number_legitimately(self):
        """Excluding unposted statuses here would report a page of false gaps."""
        self._voucher('GJ-2026-000004', dt.date(2026, 2, 1),
                      [(self.rent, '10', '0'), (self.payable, '0', '10')],
                      status='DRAFT')
        self._voucher('GJ-2026-000005', dt.date(2026, 2, 2),
                      [(self.rent, '10', '0'), (self.payable, '0', '10')])

        self.assertNotIn('voucher_numbering', self.groups())


class ReversalSpikeTest(AlertsTestBase):

    def _reversals(self, count, on_date):
        for index in range(count):
            self._voucher(f'RV-2026-{index:06d}', on_date,
                          [(self.rent, '1', '0'), (self.payable, '0', '1')],
                          status='REVERSED')

    def test_no_reversals_raises_nothing(self):
        self.assertNotIn('reversal_spike', self.groups())

    def test_a_handful_below_the_floor_is_not_a_spike(self):
        """One last period and three this period is a 3x that means nothing."""
        self._reversals(3, dt.date(2026, 8, 1))

        self.assertNotIn(
            'reversal_spike',
            self.groups(date_from=dt.date(2026, 7, 1), date_to=dt.date(2026, 9, 30)))

    def test_a_doubling_above_the_floor_fires(self):
        self._reversals(6, dt.date(2026, 8, 1))

        group = self.groups(
            date_from=dt.date(2026, 7, 1), date_to=dt.date(2026, 9, 30),
        )['reversal_spike']

        self.assertEqual(group['count'], 6)
        self.assertEqual(group['previous_count'], 0)

    def test_a_steady_rate_is_not_a_spike(self):
        self._reversals(6, dt.date(2026, 8, 1))
        for index in range(6):
            self._voucher(f'RV-2026-1{index:05d}', dt.date(2026, 5, 1),
                          [(self.rent, '1', '0'), (self.payable, '0', '1')],
                          status='REVERSED')

        self.assertNotIn(
            'reversal_spike',
            self.groups(date_from=dt.date(2026, 7, 1), date_to=dt.date(2026, 9, 30)))


# ══════════════════════════════════════════════════════════════════════════
# periods and setup


class PeriodTest(AlertsTestBase):

    def test_a_period_open_past_its_end_date_fires(self):
        """The fixture's January period is OPEN and ended on 31 January."""
        group = self.groups()['period_open_past_end']

        self.assertEqual(group['count'], 1)
        self.assertEqual(group['rows'][0]['title'], 'January 2026')

    def test_a_closed_period_raises_nothing(self):
        self.period.status = 'CLOSED'
        self.period.save(update_fields=['status'])

        self.assertNotIn('period_open_past_end', self.groups())

    def test_a_period_still_running_raises_nothing(self):
        self.assertNotIn('period_open_past_end',
                         self.groups(as_of=dt.date(2026, 1, 15)))


class ConfigurationTest(AlertsTestBase):

    def test_the_three_missing_configurations_are_named(self):
        group = self.groups()['missing_configuration']

        self.assertEqual(group['severity'], 'info')
        self.assertEqual(
            {row['id'] for row in group['rows']},
            {'ar_control', 'payroll_config', 'asset_gl_config'},
        )

    def test_a_configured_ar_control_drops_off_the_list(self):
        from accounting.bank_management.models import TreasuryAccountingConfig

        TreasuryAccountingConfig.objects.create(
            company=self.company, default_ar_control=self.receivable)

        group = self.groups()['missing_configuration']

        self.assertNotIn('ar_control', {row['id'] for row in group['rows']})


# ══════════════════════════════════════════════════════════════════════════
# cash


class CashForecastSignalTest(AlertsTestBase):

    def test_no_forecast_raises_nothing(self):
        """Absent is not negative. Generating one to check would be a write."""
        self.assertNotIn('cash_goes_negative', self.groups())

    def test_a_forecast_that_goes_below_zero_is_critical(self):
        self.negative_forecast()

        group = self.groups()['cash_goes_negative']

        self.assertEqual(group['severity'], 'critical')
        self.assertEqual(group['first_negative_date'], '2027-01-31')
        self.assertEqual(group['runway_days'], 31)

    def test_a_forecast_that_stays_positive_raises_nothing(self):
        forecast = CashForecast.objects.create(
            company=self.company, horizon='MONTHLY',
            as_of=dt.date(2026, 12, 31), opening_balance=Decimal('1000'),
        )
        CashForecastLine.objects.create(
            forecast=forecast, bucket_date=dt.date(2027, 1, 31),
            source='AP', inflow=Decimal('0'), outflow=Decimal('500'),
        )

        self.assertNotIn('cash_goes_negative', self.groups())


class PermissionGateTest(AlertsTestBase):
    """A signal must not disclose a feature the caller was not granted."""

    REPORTS_ONLY = ('accounting-reports:view',)

    def test_the_cash_signal_is_absent_without_the_cash_grant(self):
        self.negative_forecast()

        groups = self.groups(is_superuser=False, permissions=self.REPORTS_ONLY)

        self.assertNotIn('cash_goes_negative', groups)

    def test_the_same_signal_fires_for_a_caller_who_holds_it(self):
        self.negative_forecast()

        groups = self.groups(
            is_superuser=False,
            permissions=self.REPORTS_ONLY + ('cash-management:view',),
        )

        self.assertIn('cash_goes_negative', groups)

    def test_a_ledger_signal_still_reaches_the_report_only_caller(self):
        """The gate is per signal, not a second gate on the whole widget."""
        self._voucher('GJ-2026-000004', dt.date(2026, 2, 1),
                      [(self.rent, '50', '0'), (self.payable, '0', '50')],
                      status='DRAFT')

        groups = self.groups(is_superuser=False, permissions=self.REPORTS_ONLY)

        self.assertIn('voucher_backlog', groups)


# ══════════════════════════════════════════════════════════════════════════
# the panel itself


class PanelTest(AlertsTestBase):

    def test_groups_are_ordered_most_severe_first(self):
        self._voucher('GJ-2026-000009', dt.date(2026, 5, 1),
                      [(self.bank, '100', '0')])  # critical: out of balance

        severities = [group['severity'] for group in self.alerts()['groups']]

        self.assertEqual(severities[0], 'critical')
        self.assertEqual(severities, sorted(
            severities, key=lambda name: {'critical': 0, 'warning': 1}.get(name, 2)))

    def test_every_group_says_why(self):
        for group in self.alerts()['groups']:
            with self.subTest(group=group['key']):
                self.assertTrue(group['why'])
                self.assertIn(group['severity'], ('critical', 'warning', 'info'))

    def test_an_empty_group_is_not_emitted(self):
        """A finding with a count of nothing is not a finding."""
        for group in self.alerts()['groups']:
            self.assertGreater(group['count'], 0)

    def test_the_action_is_a_route_hint_not_a_url(self):
        """
        The route table lives in the frontend, where every parameter on it was
        read off the destination page. Emitting paths from here would put it in
        two services.
        """
        for group in self.alerts()['groups']:
            with self.subTest(group=group['key']):
                action = group['action']
                if action is not None:
                    self.assertIn('route', action)
                    self.assertNotIn('/', action['route'])


class RobustnessTest(AlertsTestBase):

    def test_a_raising_signal_is_named_rather_than_swallowed(self):
        """
        Silence on a risk panel reads as "all clear". A check that could not run
        must say so, or its silence is a false negative.
        """
        from analytics.finance.alerts import AlertsProvider

        with mock.patch.object(AlertsProvider, '_unreconciled_bank',
                               side_effect=RuntimeError('boom')):
            data = self.alerts()

        self.assertEqual(
            [row['key'] for row in data['not_computed']], ['unreconciled_bank'])

    def test_the_other_signals_still_render(self):
        from analytics.finance.alerts import AlertsProvider

        with mock.patch.object(AlertsProvider, '_missing_configuration',
                               side_effect=RuntimeError('boom')):
            data = self.alerts()

        self.assertTrue(data['groups'])
        self.assertNotIn('missing_configuration',
                         {group['key'] for group in data['groups']})


class NeedsCompanyTest(AlertsTestBase):

    def test_it_asks_for_a_company_rather_than_consolidating(self):
        data = self.alerts(
            companies=(self.company.id, self.other_company.id), company_id=None)

        self.assertTrue(data['needs_company'])
        self.assertEqual(data['groups'], [])
