"""
The cache: what shares an entry, what does not, and what retires one.

Keys are scoped by company/cost-centre/window rather than by user, which is
what keeps the cache O(distinct scopes) instead of O(users). That is only safe
because `is_permitted()` runs before the cache is read, and because everything
that changes the ANSWER is in the key. These tests pin the second half; the
first is `test_provider_registry`.

`CACHES` is LocMem under `RUNNING_TESTS`, so `cache.incr` behaves as it does in
production against Redis and these are real, not mocked.
"""
import datetime as dt

from django.apps import apps
from django.core.cache import cache
from django.test import TestCase

from analytics.core import cache as analytics_cache
from analytics.core.cache import DOMAINS
from analytics.signals import DOMAIN_MODELS

from .test_finance import FinanceServiceTestBase


class KeyTest(FinanceServiceTestBase):

    def key(self, **params):
        return analytics_cache.key_for(
            'finance.cashflow', self.context(**params),
            domains=(analytics_cache.DOMAIN_LEDGER,),
        )

    def test_the_same_request_twice_shares_an_entry(self):
        self.assertEqual(self.key(), self.key())

    def test_a_different_company_does_not(self):
        self.assertNotEqual(
            self.key(companies=(self.company.id,)),
            self.key(companies=(self.other_company.id,)),
        )

    def test_a_different_window_does_not(self):
        self.assertNotEqual(
            self.key(date_from=dt.date(2026, 1, 1), date_to=dt.date(2026, 6, 30)),
            self.key(date_from=dt.date(2026, 7, 1), date_to=dt.date(2026, 12, 31)),
        )

    def test_a_different_granularity_does_not(self):
        self.assertNotEqual(self.key(granularity='month'), self.key(granularity='quarter'))

    def test_include_unposted_changes_the_key(self):
        """
        It changes every figure the provider returns -- the same window with
        drafts in is a different answer, not a different presentation -- so two
        callers differing only in this flag must not share an entry.
        """
        posted = self.context()
        provisional = self.context()
        object.__setattr__(provisional, 'include_unposted', True)

        self.assertNotEqual(
            analytics_cache.key_for('finance.cashflow', posted),
            analytics_cache.key_for('finance.cashflow', provisional),
        )

    def test_two_grants_with_no_company_chosen_do_not_share(self):
        """
        Both callers selected nothing; they hold different companies. Sharing
        here would serve one of them the other's ledger.
        """
        self.assertNotEqual(
            self.key(companies=(self.company.id,), company_id=None),
            self.key(companies=(self.company.id, self.other_company.id), company_id=None),
        )

    def test_cache_extra_separates_two_dimensions_of_one_provider(self):
        context = self.context()
        self.assertNotEqual(
            analytics_cache.key_for('finance.x', context, extra={'by': 'supplier'}),
            analytics_cache.key_for('finance.x', context, extra={'by': 'party'}),
        )


class InvalidationTest(TestCase):

    def test_bumping_a_domain_changes_every_key_that_reads_it(self):
        class FakeContext:
            company_id = 'c1'
            cost_center_id = None
            date_from = date_to = as_of = None
            granularity = None
            include_unposted = False
            scoped_company_ids = ('c1',)

        context = FakeContext()
        before = analytics_cache.key_for(
            'finance.cashflow', context, domains=(analytics_cache.DOMAIN_LEDGER,))

        analytics_cache.bump_domain(analytics_cache.DOMAIN_LEDGER)

        after = analytics_cache.key_for(
            'finance.cashflow', context, domains=(analytics_cache.DOMAIN_LEDGER,))
        self.assertNotEqual(before, after)

    def test_bumping_one_domain_leaves_another_alone(self):
        """Otherwise every write would flush everything and the domains buy nothing."""
        class FakeContext:
            company_id = 'c1'
            cost_center_id = None
            date_from = date_to = as_of = None
            granularity = None
            include_unposted = False
            scoped_company_ids = ('c1',)

        context = FakeContext()
        unrelated_before = analytics_cache.key_for(
            'finance.budget', context, domains=(analytics_cache.DOMAIN_BUDGET,))

        analytics_cache.bump_domain(analytics_cache.DOMAIN_LEDGER)

        unrelated_after = analytics_cache.key_for(
            'finance.budget', context, domains=(analytics_cache.DOMAIN_BUDGET,))
        self.assertEqual(unrelated_before, unrelated_after)

    def test_an_unknown_domain_is_refused(self):
        """A typo in a provider's `cache_domains` must not silently cache forever."""
        with self.assertRaises(ValueError):
            analytics_cache.bump_domain('not-a-domain')

    def test_a_missing_counter_seeds_to_two(self):
        """
        Not to one. An entry written against the assumed default of 1 must not
        be silently reused after the counter is evicted.
        """
        cache.delete('erp:analytics:domain:ledger')

        self.assertEqual(analytics_cache.bump_domain(analytics_cache.DOMAIN_LEDGER), 2)


class SignalTableTest(TestCase):
    """
    Every key in `DOMAIN_MODELS` must name a model that exists.

    The receivers dispatch on `sender._meta.label_lower`, so a wrong label does
    not raise -- it matches nothing, forever, and the only symptom is a stale
    dashboard nobody connects to a typo. Two of these were wrong when the table
    was first written (`vendor_bill.vendorbill` for `procurement.vendorbill`),
    which is why this test exists.
    """

    def test_every_model_in_the_invalidation_table_exists(self):
        known = {model._meta.label_lower for model in apps.get_models()}

        missing = sorted(set(DOMAIN_MODELS) - known)

        self.assertEqual(missing, [], f'Unknown model labels in DOMAIN_MODELS: {missing}')

    def test_every_declared_domain_is_a_real_domain(self):
        for label, domains in DOMAIN_MODELS.items():
            for domain in domains:
                self.assertIn(domain, DOMAINS, f'{label} declares unknown domain {domain!r}')

    def test_stock_documents_retire_the_inventory_widgets(self):
        for label in ('material_issue.materialissue', 'stock_transfer.stocktransfer',
                      'stock_adjustment.stockadjustment', 'manage_material_recieve.goodsreceiptnote',
                      'warehouse_management.warehouse', 'inventory_management.item'):
            with self.subTest(label=label):
                self.assertIn(analytics_cache.DOMAIN_INVENTORY, DOMAIN_MODELS[label])

    def test_sales_production_and_intercompany_documents_retire_their_tabs(self):
        sales = ('quotation.quotation', 'sales_order.salesorder', 'delivery.delivery', 'sales_invoice.salesinvoice',
                 'sales_return.salesreturn', 'sales_return.creditnote', 'sales_return.debitnote',
                 'receivables.arsettlement', 'receivables.arwriteoff', 'receivables.withholdingcertificate',
                 'receivables.dunninglog', 'revenue.revenuerun', 'revenue.deferredrevenueschedule',
                 'customer_management.customer', 'sales_setup.salesaccountingconfig',
                 'receipt_management.receipt', 'intercompany.intercompanyrelation',
                 'intercompany.intercompanyorderlink', 'intercompany.intercompanydeliverylink',
                 'intercompany.intercompanyinvoicelink', 'intercompany.intercompanyreturnlink')
        production = ('production_order.productionorder', 'production_execution.productionissue',
                      'production_execution.productionreceipt', 'production_execution.operationlog',
                      'production_costing.productioncostsheet', 'production_costing.overheadtrueuprun',
                      'production_setup.workcenter', 'production_setup.productionaccountingconfig')
        for labels, domain in ((sales, analytics_cache.DOMAIN_SALES), (production, analytics_cache.DOMAIN_PRODUCTION)):
            for label in labels:
                with self.subTest(label=label):
                    self.assertIn(domain, DOMAIN_MODELS.get(label, ()))

    def test_ledger_and_balance_rows_are_deliberately_not_mapped(self):
        """
        One approval writes a ledger row, a balance row and a cost layer per
        line; mapping them would queue a counter bump per row. The document
        header is saved in the same transaction and is one bump for the same
        invalidation.
        """
        for label in ('stock_management.inventorystockledger',
                      'stock_management.warehousestockbalance',
                      'stock_management.stockcostlayer'):
            with self.subTest(label=label):
                self.assertNotIn(label, DOMAIN_MODELS)

    def test_saving_a_stock_document_bumps_inventory_after_commit(self):
        from django.db.models.signals import post_save
        from inventory_management.material_issue.models import MaterialIssue

        before = analytics_cache.get_domain_version(analytics_cache.DOMAIN_INVENTORY)
        with self.captureOnCommitCallbacks(execute=True):
            post_save.send(sender=MaterialIssue, instance=None, created=False)

        self.assertGreater(
            analytics_cache.get_domain_version(analytics_cache.DOMAIN_INVENTORY), before)
