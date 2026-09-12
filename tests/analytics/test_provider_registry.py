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
"""
from django.test import TestCase
from django.urls import resolve, reverse

from analytics.core.provider import PROVIDERS
from analytics.finance import registry  # noqa: F401  -- populates PROVIDERS
from analytics.finance.base import FinanceProvider

#: provider key -> (url name, the (feature, action) its view decorator declares)
#:
#: Written out rather than introspected: the point is to state independently
#: what each endpoint is gated on, so a change to either side has to be made
#: here too and cannot pass unnoticed.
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
        self.assertEqual(sorted(PROVIDERS), sorted(EXPECTED))


def _all_subclasses(cls):
    for subclass in cls.__subclasses__():
        yield subclass
        yield from _all_subclasses(subclass)
