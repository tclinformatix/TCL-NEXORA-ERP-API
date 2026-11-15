"""
The registry, and the permission parity nobody else checks.

## Why this file exists

HRM's `catalog.validate()` asserts, for every HRM widget, that
`widget.requires == provider.requires`. It deliberately refuses to do the same
for an ERP widget -- it cannot import ERP's classes, and an ERP `Widget` that
names a `provider` is an error there. So across the wire that parity is
enforced by nobody, and a provider quietly requiring `cash-management:view`
while the manifest offers it on `accounting-reports:view` would ship a widget
the manifest promises and the endpoint refuses.

This is ERP's half: every provider's `requires` matches the decorator on the
action that serves it. The third side -- that HRM's `Widget.requires` matches
this -- is a table in `tests/dashboard_test_cases`.

## Inventory and procurement, since their provider-registry conversion

`inventory.inbound` and `inventory.work`/`procurement.work` are gated on more
than `EXPECTED`'s one-pair model can state exactly:

  * `inventory.inbound`'s endpoint ANDs `stock-analytics:view` with EITHER
    purchasing grant in `InboundGoods.PURCHASING_VIEWERS` (see that module's
    docstring). `requires` only carries the first half -- the second is
    re-checked in `InboundGoods.is_permitted()` -- so `EXPECTED` states the
    primary gate and `InboundGoodsGateTest` below checks the rest directly.
  * `inventory.work`/`procurement.work` are gated on ANY of a ten/nine-pair
    `GRANTS` tuple, not one pair, so they are asserted separately rather than
    forced through `EXPECTED`'s single-pair shape.
"""
from django.test import TestCase
from django.urls import resolve, reverse

from analytics.core.provider import PROVIDERS
from analytics.finance import registry as finance_registry  # noqa: F401
from analytics.finance.base import FinanceProvider
from analytics.inventory import registry as inventory_registry  # noqa: F401
from analytics.inventory.inbound import PURCHASING_VIEWERS
from analytics.inventory.work import GRANTS as INVENTORY_WORK_GRANTS
from analytics.procurement import registry as procurement_registry  # noqa: F401
from analytics.procurement.work import GRANTS as PROCUREMENT_WORK_GRANTS
from analytics.sales import registry as sales_registry  # noqa: F401

#: provider key -> (url name, the (feature, action) its view decorator declares)
#:
#: Written out rather than introspected: the point is to state independently
#: what each endpoint is gated on, so a change to either side has to be made
#: here too and cannot pass unnoticed. `inventory.work`/`procurement.work`
#: are checked separately below (a GRANTS tuple, not one pair); this table
#: still lists every OTHER registered provider, checked by
#: `test_the_expected_table_covers_every_registered_provider`.
EXPECTED = {
    'finance.cashflow': (
        'analytics:analytics-finance-cashflow', ('accounting-reports', 'view')),
    'finance.cashflow_series': (
        'analytics:analytics-finance-cashflow-series', ('accounting-reports', 'view')),
    'finance.cash_position': (
        'analytics:analytics-finance-cash-position', ('cash-management', 'view')),
    'finance.cash_forecast': (
        'analytics:analytics-finance-cash-forecast', ('cash-management', 'view')),
    'finance.margins': (
        'analytics:analytics-finance-margins', ('accounting-reports', 'view')),
    'finance.ap_ageing': (
        'analytics:analytics-finance-ap-ageing', ('accounting-reports', 'view')),
    'finance.ar_by_party': (
        'analytics:analytics-finance-ar-by-party', ('accounting-reports', 'view')),
    # The one widget on this tab that is NOT gated on the report feature.
    # Every figure on it comes from the project budget engine.
    'finance.budget_variance': (
        'analytics:analytics-finance-budget-variance', ('project-reports', 'view')),
    'finance.alerts': (
        'analytics:analytics-finance-alerts', ('accounting-reports', 'view')),
    'finance.position': (
        'analytics:analytics-finance-position', ('accounting-reports', 'view')),
    'finance.performance': (
        'analytics:analytics-finance-performance', ('accounting-reports', 'view')),
    'finance.party_balances': (
        'analytics:analytics-finance-party-balances', ('accounting-reports', 'view')),
    'finance.account_balance': (
        'analytics:analytics-finance-account-balance', ('accounting-reports', 'view')),
    'inventory.attention': (
        'analytics:analytics-inventory-attention', ('stock-analytics', 'view')),
    'inventory.summary': (
        'analytics:analytics-inventory-summary', ('stock-analytics', 'view')),
    'inventory.flow': (
        'analytics:analytics-inventory-flow', ('stock-analytics', 'view')),
    'inventory.series': (
        'analytics:analytics-inventory-series', ('stock-analytics', 'view')),
    # AND's a purchasing grant too -- see `InboundGoodsGateTest`.
    'inventory.inbound': (
        'analytics:analytics-inventory-inbound', ('stock-analytics', 'view')),
    'procurement.summary': (
        'analytics:analytics-procurement-summary', ('procurement-reports', 'view')),
    'procurement.series': (
        'analytics:analytics-procurement-series', ('procurement-reports', 'view')),
    'procurement.attention': (
        'analytics:analytics-procurement-attention', ('procurement-reports', 'view')),
    'procurement.prices': (
        'analytics:analytics-procurement-prices', ('procurement-reports', 'view')),
    'procurement.payables': (
        'analytics:analytics-procurement-payables', ('procurement-reports', 'view')),
    'sales.summary': ('analytics:analytics-sales-summary', ('sales-reports', 'view')),
    'sales.series': ('analytics:analytics-sales-series', ('sales-reports', 'view')),
    'sales.customers': ('analytics:analytics-sales-customers', ('sales-reports', 'view')),
    'sales.ageing': ('analytics:analytics-sales-ageing', ('sales-reports', 'view')),
    'production.summary': ('analytics:analytics-production-summary', ('production-reports', 'view')),
    'production.series': ('analytics:analytics-production-series', ('production-reports', 'view')),
    'production.items': ('analytics:analytics-production-items', ('production-reports', 'view')),
    'production.work_centers': ('analytics:analytics-production-work-centers', ('production-reports', 'view')),
}

#: The two `GRANTS`-gated providers, checked outside `EXPECTED`/`ParityTest`.
WORK_PROVIDERS = {
    'inventory.work': ('analytics:analytics-inventory-work', INVENTORY_WORK_GRANTS),
    'procurement.work': ('analytics:analytics-procurement-work', PROCUREMENT_WORK_GRANTS),
}


class RegistryTest(TestCase):

    def test_every_finance_provider_is_registered(self):
        """
        A provider in a module nobody imports does not exist, and the failure
        is a 500 on the widget rather than anything at startup. `registry.py`
        is the one place that has to be edited; this is what makes forgetting
        it a test failure.
        """
        on_disk = {cls.key for cls in _all_subclasses(FinanceProvider) if cls.key}

        self.assertEqual(
            sorted(on_disk - set(PROVIDERS)), [],
            'Provider classes exist but were never registered — is the module '
            'imported by analytics.finance.registry?',
        )

    def test_every_registered_provider_declares_what_it_reads(self):
        """
        A provider with a TTL but no `cache_domains` is cached and never
        invalidated: it would serve a stale balance until the TTL expired, with
        no write able to retire it.
        """
        for key, cls in PROVIDERS.items():
            if cls.cache_ttl is not None:
                self.assertTrue(
                    cls.cache_domains,
                    f'{key} is cacheable but declares no cache_domains.',
                )

    def test_every_registered_provider_is_gated(self):
        for key, cls in PROVIDERS.items():
            self.assertTrue(cls.requires, f'{key} declares no `requires`.')


class ParityTest(TestCase):

    def test_each_provider_requires_what_its_endpoint_requires(self):
        for key, (_, expected_pair) in EXPECTED.items():
            with self.subTest(provider=key):
                self.assertIn(key, PROVIDERS)
                self.assertEqual(
                    tuple(PROVIDERS[key].requires), (expected_pair,),
                    f'{key} and its endpoint disagree about who may see it.',
                )

    def test_each_expected_route_resolves(self):
        """
        A provider whose route is not mounted is worse than absent: the
        `@require_hrm_permission` pairs register at IMPORT time, so an
        unmounted viewset makes its feature ungrantable and the screen goes
        dark with no error to explain why.
        """
        for key, (url_name, _) in EXPECTED.items():
            with self.subTest(provider=key):
                match = resolve(reverse(url_name))
                self.assertIsNotNone(match)

    def test_the_expected_table_covers_every_registered_provider(self):
        """So adding a provider without stating its gate here fails loudly."""
        self.assertEqual(
            sorted(PROVIDERS), sorted(set(EXPECTED) | set(WORK_PROVIDERS)))


class WorkProviderGateTest(TestCase):
    """`inventory.work`/`procurement.work`: gated on ANY of a GRANTS tuple,
    not the single (feature, action) pair `ParityTest` checks everything
    else against."""

    def test_each_work_provider_requires_its_grants_tuple(self):
        for key, (_, grants) in WORK_PROVIDERS.items():
            with self.subTest(provider=key):
                self.assertIn(key, PROVIDERS)
                self.assertEqual(
                    tuple(PROVIDERS[key].requires), tuple(grants),
                    f'{key} and its endpoint disagree about who may see it.',
                )

    def test_each_work_route_resolves(self):
        for key, (url_name, _) in WORK_PROVIDERS.items():
            with self.subTest(provider=key):
                self.assertIsNotNone(resolve(reverse(url_name)))


class InboundGoodsGateTest(TestCase):
    """`inventory.inbound`'s second, ANDed gate -- see `InboundGoods.is_permitted`."""

    def test_requires_states_the_primary_gate_only(self):
        self.assertEqual(
            tuple(PROVIDERS['inventory.inbound'].requires),
            (('stock-analytics', 'view'),),
        )

    def test_is_permitted_also_needs_a_purchasing_grant(self):
        provider_cls = PROVIDERS['inventory.inbound']

        stock_only = _FakeContext(permissions={'stock-analytics:view'})
        self.assertFalse(provider_cls(stock_only).is_permitted())

        for feature, action in PURCHASING_VIEWERS:
            with self.subTest(feature=feature, action=action):
                both = _FakeContext(
                    permissions={'stock-analytics:view', f'{feature}:{action}'})
                self.assertTrue(provider_cls(both).is_permitted())


class _FakeContext:
    """The sliver of `ERPAnalyticsContext` `is_permitted()` reads."""

    def __init__(self, permissions):
        self.permissions = frozenset(permissions)
        self.is_superuser = False

    def has(self, feature, action='view'):
        return f'{feature}:{action}' in self.permissions

    def has_any(self, pairs):
        return any(self.has(feature, action) for feature, action in pairs)


def _all_subclasses(cls):
    for subclass in cls.__subclasses__():
        yield subclass
        yield from _all_subclasses(subclass)
