"""
Margins, payables, receivables and budget: the four widgets that can be wrong
in the same way -- by reporting a zero where the honest answer is "not set up".

Built on the same `LedgerFixture` as the rest of the finance suite:

    bank 1,000            / equity 1,000        (opening capital, 2 Jan)
    receivable 500        / sales 500           (credit sale, 10 Jan)
    rent 200              / payable 200         (rent on credit, 15 Jan)

Income 500, expenditure 200, result 300 -- a 60% net margin, and no
cost-of-sales account anywhere, which is exactly the state
`test_gross_margin_is_unavailable_without_a_cost_of_sales_root` exists to pin.
"""
import datetime as dt
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType

from accounting.bank_management.models import TreasuryAccountingConfig
from accounting.subsidiary_ledger_management.models import (
    SubsidiaryEntity,
    SubsidiaryEntityType,
)
from analytics.core.provider import get_provider
from project_management.models import Project
from project_management.planning_and_forecasting.models.budget import (
    BudgetVariance,
    BudgetVersion,
    ProjectBudget,
)

from .test_finance import FinanceServiceTestBase


class WorkingCapitalTestBase(FinanceServiceTestBase):

    def widget(self, key, **params):
        """One provider's `data` block, built over a real context."""
        return get_provider(key)(self.context(**params)).build()

    def customer(self, name='Northern Contracting'):
        """A subsidiary entity to tag a receivable line to."""
        return SubsidiaryEntity.objects.create(
            company=self.company,
            entity_type=SubsidiaryEntityType.CUSTOMER,
            content_type=ContentType.objects.get_for_model(Project),
            object_id=name,
            display_name=name,
        )

    def ar_control(self, account=None):
        config, _ = TreasuryAccountingConfig.objects.get_or_create(
            company=self.company)
        config.default_ar_control = account or self.receivable
        config.save(update_fields=['default_ar_control'])
        return config


# ══════════════════════════════════════════════════════════════════════════
# margins


class MarginsTest(WorkingCapitalTestBase):

    def test_net_margin_is_the_result_over_income(self):
        data = self.widget('finance.margins')

        self.assertEqual(Decimal(data['income']), Decimal('500.00'))
        self.assertEqual(Decimal(data['expenditure']), Decimal('200.00'))
        self.assertEqual(Decimal(data['result']), Decimal('300.00'))
        self.assertAlmostEqual(data['net_margin'], 60.0, places=6)

    def test_net_margin_is_null_rather_than_zero_without_income(self):
        """
        A company that booked nothing has no margin. Reporting 0% asserts it has
        a bad one, which is a different and untrue statement.
        """
        data = self.widget('finance.margins',
                           date_from=dt.date(2026, 6, 1),
                           date_to=dt.date(2026, 6, 30))

        self.assertEqual(Decimal(data['income']), Decimal('0.00'))
        self.assertIsNone(data['net_margin'])

    def test_gross_margin_is_unavailable_without_a_cost_of_sales_root(self):
        """
        This chart types rent and cement identically. Deriving a gross margin
        from it would invent a distinction the chart does not draw.
        """
        data = self.widget('finance.margins')

        self.assertFalse(data['gross_available'])
        self.assertIn('cost-of-sales', data['gross_reason'])
        self.assertNotIn('gross_margin', data)

    def test_gross_margin_appears_once_the_chart_names_a_cost_of_sales_root(self):
        cogs = self._account('42', 'Cost of Sales', 'EXPENDITURE',
                             parent=self.expenditure)
        self._voucher('GJ-2026-000010', dt.date(2026, 2, 1),
                      [(cogs, '150', '0'), (self.payable, '0', '150')])

        data = self.widget('finance.margins')

        self.assertTrue(data['gross_available'])
        self.assertEqual(Decimal(data['cogs']), Decimal('150.00'))
        self.assertEqual(Decimal(data['gross_profit']), Decimal('350.00'))
        self.assertAlmostEqual(data['gross_margin'], 70.0, places=6)
        self.assertEqual(data['cogs_account']['code'], '42')
        self.assertEqual(data['gross_source'], 'name')

    def test_the_cost_of_sales_subtree_is_included_not_just_the_root(self):
        """
        A chart that posts to children of the cost-of-sales head must not report
        zero direct cost because the head itself carries no lines.
        """
        cogs = self._account('42', 'Cost of Sales', 'EXPENDITURE',
                             parent=self.expenditure, is_header=True)
        materials = self._account('421', 'Materials', 'EXPENDITURE', parent=cogs)
        self._voucher('GJ-2026-000011', dt.date(2026, 2, 1),
                      [(materials, '90', '0'), (self.payable, '0', '90')])

        data = self.widget('finance.margins')

        self.assertEqual(Decimal(data['cogs']), Decimal('90.00'))
        self.assertEqual(data['cogs_account']['account_count'], 2)

    def test_configured_cogs_accounts_win_over_the_name_guess_f3(self):
        """
        Sales and inventory name their cost-of-sales accounts. Those are used
        first, whatever they are called, and the name guess is not consulted.
        """
        from inventory_management.models import ItemCategory
        direct = self._account('43', 'Direct Materials', 'EXPENDITURE', parent=self.expenditure)
        self._account('42', 'Cost of Sales', 'EXPENDITURE', parent=self.expenditure)
        ItemCategory.objects.create(company=self.company, code='F3-GDS', name='Goods', cogs_account=direct)
        self._voucher('GJ-2026-000012', dt.date(2026, 2, 1),
                      [(direct, '120', '0'), (self.payable, '0', '120')])

        data = self.widget('finance.margins')

        self.assertTrue(data['gross_available'])
        self.assertEqual(data['gross_source'], 'configured')
        self.assertEqual(Decimal(data['cogs']), Decimal('120.00'))
        self.assertEqual(data['cogs_account']['code'], '43')

    def test_the_shallowest_match_wins(self):
        """A parent and its child both matching must resolve to the parent."""
        head = self._account('42', 'Cost of Sales', 'EXPENDITURE',
                             parent=self.expenditure, is_header=True)
        self._account('421', 'Cost of Sales — Materials', 'EXPENDITURE', parent=head)

        data = self.widget('finance.margins')

        self.assertEqual(data['cogs_account']['code'], '42')

    def test_the_expense_mix_ranks_the_periods_spend(self):
        data = self.widget('finance.margins')

        self.assertEqual(len(data['expense_mix']), 1)
        self.assertEqual(data['expense_mix'][0]['label'], 'Rent')
        self.assertEqual(Decimal(data['expense_mix'][0]['value']), Decimal('200.00'))
        self.assertAlmostEqual(data['expense_mix'][0]['share'], 100.0, places=6)

    def test_the_comparison_window_is_the_preceding_one_of_equal_length(self):
        data = self.widget('finance.margins',
                           date_from=dt.date(2026, 2, 1), date_to=dt.date(2026, 2, 28))

        self.assertEqual(data['comparison']['window']['to'], '2026-01-31')
        self.assertEqual(Decimal(data['comparison']['income']), Decimal('500.00'))


# ══════════════════════════════════════════════════════════════════════════
# payables


class ApAgeingTest(WorkingCapitalTestBase):

    def test_a_company_with_no_bills_reports_zero_rather_than_refusing(self):
        """
        Zero is the honest answer here, unlike the AR control account: there is
        no configuration to be missing, only bills that do not exist.
        """
        data = self.widget('finance.ap_ageing')

        self.assertTrue(data['available'])
        self.assertEqual(Decimal(data['ap']['total']), Decimal('0.00'))
        self.assertEqual(Decimal(data['gr_ir']['total']), Decimal('0.00'))
        self.assertEqual(data['supplier_count'], 0)

    def test_every_bucket_is_present_even_when_empty(self):
        """A missing bucket reads as a bucket with nothing in it; both must show."""
        data = self.widget('finance.ap_ageing')

        keys = [row['key'] for row in data['ap']['by_bucket']]
        self.assertEqual(
            keys, ['current', '1_30', '31_60', '61_90', '90_plus'])
        self.assertEqual(keys, data['buckets'])

    def test_the_invoice_date_caveat_is_on_the_payload(self):
        """
        `ap_aging` ages from the supplier invoice date, not the due date. The
        difference is two buckets on 60-day terms, and it is stated rather than
        silently corrected -- correcting it would put this widget and the
        payables report at odds.
        """
        data = self.widget('finance.ap_ageing')

        self.assertIn('supplier invoice date', data['ageing_basis'])
        self.assertIn('due date', data['ageing_basis'])

    def test_the_report_answers_for_the_dashboards_company_not_the_requests(self):
        """
        `PayablesReportUtils` normally sniffs its company off the request. The
        override is what stops this widget answering for a different company
        than the rest of the page -- and it is why these tests can run with no
        request at all.
        """
        from analytics.finance.payables import _ScopedPayables

        utils = _ScopedPayables(None, self.company)

        self.assertEqual(utils._company(), self.company)

    def test_amounts_cross_the_wire_as_strings(self):
        """`ap_aging` returns raw Decimals; JSON would lose the precision."""
        data = self.widget('finance.ap_ageing')

        self.assertIsInstance(data['ap']['total'], str)
        self.assertIsInstance(data['grand_total'], str)


# ══════════════════════════════════════════════════════════════════════════
# receivables


class ArByPartyTest(WorkingCapitalTestBase):

    def test_it_refuses_rather_than_reporting_zero_without_a_control_account(self):
        data = self.widget('finance.ar_by_party')

        self.assertFalse(data['available'])
        self.assertIn('AR control account', data['reason'])
        self.assertEqual(data['rows'], [])

    def test_an_untagged_balance_gets_its_own_row_rather_than_vanishing(self):
        """
        The fixture's receivable carries no party. Dropping it would produce a
        breakdown whose total disagreed with the control account -- which is
        the specific failure this row exists to prevent.
        """
        self.ar_control()

        data = self.widget('finance.ar_by_party')

        self.assertTrue(data['available'])
        self.assertEqual(Decimal(data['total']), Decimal('500.00'))
        self.assertEqual(len(data['rows']), 1)
        self.assertTrue(data['rows'][0]['untagged'])
        self.assertEqual(data['party_count'], 0)

    def test_the_rows_sum_to_the_control_account_balance(self):
        customer = self.customer()
        entry = self._voucher('GJ-2026-000020', dt.date(2026, 3, 1),
                              [(self.receivable, '300', '0'), (self.sales, '0', '300')])
        line = entry.lines.get(account=self.receivable)
        line.subsidiary_entity = customer
        line.save(update_fields=['subsidiary_entity'])
        self.ar_control()

        data = self.widget('finance.ar_by_party')
        total = sum(Decimal(row['value']) for row in data['rows'])

        self.assertEqual(Decimal(data['total']), Decimal('800.00'))
        self.assertEqual(total, Decimal('800.00'))
        self.assertEqual(data['party_count'], 1)

    def test_posting_age_is_labelled_as_posting_age_and_not_as_an_ageing(self):
        self.ar_control()

        data = self.widget('finance.ar_by_party', as_of=dt.date(2026, 2, 10))

        self.assertFalse(data['ageing_available'])
        self.assertIn('due date per open item', data['ageing_reason'])
        # 10 Jan to 10 Feb.
        self.assertEqual(data['rows'][0]['posting_age_days'], 31)
        self.assertIn('not an invoice age', data['posting_age_note'])

    def test_the_control_accounts_children_are_included(self):
        retention = self._account('121', 'Retention receivable', 'ASSET',
                                  parent=self.receivable)
        self._voucher('GJ-2026-000021', dt.date(2026, 4, 1),
                      [(retention, '75', '0'), (self.sales, '0', '75')])
        self.ar_control()

        data = self.widget('finance.ar_by_party')

        self.assertEqual(Decimal(data['total']), Decimal('575.00'))
        self.assertEqual(data['account_count'], 2)


# ══════════════════════════════════════════════════════════════════════════
# budget


class BudgetVarianceTest(WorkingCapitalTestBase):

    def budget_version(self, project_code='PRJ-1'):
        project = Project.objects.create(
            project_code=project_code, project_name='Test Project')
        budget = ProjectBudget.objects.create(
            project=project, company=self.company, title='Test Budget')
        return BudgetVersion.objects.create(budget=budget, version_no=1)

    def variance(self, version, as_of, cost_type, planned, actual, committed='0'):
        planned, actual = Decimal(planned), Decimal(actual)
        committed = Decimal(committed)
        return BudgetVariance.objects.create(
            version=version, as_of_date=as_of, cost_type=cost_type,
            planned_base=planned, committed_base=committed, actual_base=actual,
            variance_base=planned - (committed + actual),
        )

    def test_it_refuses_rather_than_reporting_zero_variance_before_a_sync(self):
        """
        "Exactly on budget" and "nobody has run the numbers" are different
        statements, and only the second is true here.
        """
        data = self.widget('finance.budget_variance')

        self.assertFalse(data['available'])
        self.assertIn('sync actuals', data['reason'])

    def test_the_totals_come_from_the_rows_with_no_cost_type(self):
        """
        Summing every row would double the planned figure: the engine writes one
        row per cost type PLUS a version total, and committed cost lands only on
        the total because it is known per project, not per type.
        """
        version = self.budget_version()
        as_of = dt.date(2026, 6, 30)
        self.variance(version, as_of, 'labor', '600', '400')
        self.variance(version, as_of, 'procurement', '400', '100')
        self.variance(version, as_of, None, '1000', '500', committed='200')

        data = self.widget('finance.budget_variance')

        self.assertTrue(data['available'])
        self.assertEqual(Decimal(data['totals']['planned']), Decimal('1000.00'))
        self.assertEqual(Decimal(data['totals']['committed']), Decimal('200.00'))
        self.assertEqual(Decimal(data['totals']['actual']), Decimal('500.00'))
        self.assertEqual(Decimal(data['totals']['variance']), Decimal('300.00'))
        self.assertFalse(data['totals']['over_budget'])

    def test_only_the_latest_sync_is_read(self):
        version = self.budget_version()
        self.variance(version, dt.date(2026, 3, 31), None, '1000', '100')
        self.variance(version, dt.date(2026, 6, 30), None, '1000', '900')

        data = self.widget('finance.budget_variance')

        self.assertEqual(data['as_at'], '2026-06-30')
        self.assertEqual(Decimal(data['totals']['actual']), Decimal('900.00'))

    def test_each_version_is_read_at_its_own_latest_date(self):
        """
        One global maximum would drop every project not synced on the same day
        as the most recently synced one.
        """
        first = self.budget_version('PRJ-1')
        second = self.budget_version('PRJ-2')
        self.variance(first, dt.date(2026, 3, 31), None, '100', '10')
        self.variance(second, dt.date(2026, 6, 30), None, '200', '20')

        data = self.widget('finance.budget_variance')

        self.assertEqual(data['version_count'], 2)
        self.assertEqual(Decimal(data['totals']['planned']), Decimal('300.00'))

    def test_the_staleness_of_the_last_sync_is_reported(self):
        version = self.budget_version()
        self.variance(version, dt.date(2026, 6, 30), None, '100', '10')

        data = self.widget('finance.budget_variance', as_of=dt.date(2026, 7, 31))

        self.assertEqual(data['stale_days'], 31)
        self.assertTrue(data['is_stale_sync'])

    def test_projects_are_ranked_worst_overrun_first(self):
        first = self.budget_version('PRJ-1')
        second = self.budget_version('PRJ-2')
        as_of = dt.date(2026, 6, 30)
        self.variance(first, as_of, None, '1000', '200')     # under
        self.variance(second, as_of, None, '100', '900')     # over

        data = self.widget('finance.budget_variance')

        self.assertEqual(data['by_project'][0]['key'], 'PRJ-2')
        self.assertTrue(data['by_project'][0]['over_budget'])
        self.assertFalse(data['by_project'][1]['over_budget'])

    def test_the_axis_is_stated_because_it_is_not_the_page_s(self):
        version = self.budget_version()
        self.variance(version, dt.date(2026, 6, 30), None, '100', '10')

        data = self.widget('finance.budget_variance')

        self.assertIn('not the same axis', data['axis_note'])


class NeedsCompanyTest(WorkingCapitalTestBase):
    """Every widget must refuse to consolidate two charts of accounts."""

    KEYS = ('finance.margins', 'finance.ap_ageing',
            'finance.ar_by_party', 'finance.budget_variance')

    def test_every_widget_asks_for_a_company(self):
        for key in self.KEYS:
            with self.subTest(widget=key):
                data = self.widget(
                    key,
                    companies=(self.company.id, self.other_company.id),
                    company_id=None,
                )
                self.assertTrue(data['needs_company'])
                self.assertTrue(data['has_scope'])

    def test_a_caller_with_no_company_is_told_so_differently(self):
        for key in self.KEYS:
            with self.subTest(widget=key):
                data = self.widget(key, companies=(), company_id=None)
                self.assertFalse(data['has_scope'])
                self.assertFalse(data['needs_company'])
