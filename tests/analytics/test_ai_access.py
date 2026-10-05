"""
`ai_access`: the AI assistant's door into `analytics.core`'s providers.

The ERP twin of `TCL HRM API/tests/ai_access_test_cases/test_views.py`. Same
three things worth being paranoid about, in the same order:

1. **Only declared datasets are reachable.** A provider with `ai_summary`
   unset must be refused by name, never merely "not returned" -- a 400 for an
   internal provider key is what stops someone finding out one exists by
   trying names.
2. **The scope is the caller's, not the assistant's** -- this endpoint calls
   the exact same provider `analytics.finance.views` does, through the same
   `ERPAnalyticsContext`, so it shares no separate leak surface.
3. **A caller without the provider's permission gets nothing, not a 403 that
   confirms the dataset exists.**

Built the same way `CachedViewTest` in `test_inventory_dashboard.py` tests
inventory's views: a real `ERPAnalyticsContext`, `ERPAnalyticsContext.build`
mocked to return it so no test makes the HRM HMAC round trip, and the view
called directly rather than through the URL dispatcher.
"""
from unittest import mock

from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from analytics.core.context import ERPAnalyticsContext
from analytics.core.provider import PROVIDERS, AnalyticsProvider
from analytics.finance import registry  # noqa: F401  (import side effect populates PROVIDERS)

from ai_access.views import AIAccessViewSet, _ai_datasets

from .test_finance_alerts import AlertsTestBase

DATASET = 'finance.alerts'


class _UndeclaredProvider(AnalyticsProvider):
    """A provider that deliberately never opts into `ai_access`.

    Every REAL provider across finance/inventory/procurement is now declared
    (see docs/claude-tasks/ai-request-understanding/plan.md, ERP entry), so
    searching `PROVIDERS` for one with `ai_summary is None` -- the previous
    approach -- no longer finds anything and would make this test's own
    coverage of "still refused, never opted in" silently untestable.

    Deliberately NOT `@register`ed -- registering it would add a permanent,
    non-conforming entry to the shared `PROVIDERS` dict that other
    registry-wide tests (`test_provider_registry.py`) iterate over and
    assert every entry is properly gated. Instead each test below patches it
    into `PROVIDERS` only for its own duration via `mock.patch.dict`.
    """

    key = 'test.undeclared_dummy'

    def build(self):
        return {}


class AIAccessBase(AlertsTestBase):

    def _request(self, **params):
        return Request(APIRequestFactory().get('/api/ai-access/query/', params))

    def datasets_response(self, context):
        with mock.patch.object(ERPAnalyticsContext, 'build', return_value=context):
            return AIAccessViewSet().datasets(self._request())

    def query_response(self, context, **params):
        params.setdefault('dataset', DATASET)
        with mock.patch.object(ERPAnalyticsContext, 'build', return_value=context):
            return AIAccessViewSet().query(self._request(**params))


class DatasetListingTests(AIAccessBase):

    def test_the_declared_dataset_is_listed_with_its_metrics(self):
        response = self.datasets_response(self.context())

        keys = [row['dataset'] for row in response.data['datasets']]
        self.assertIn(DATASET, keys)

        entry = next(r for r in response.data['datasets'] if r['dataset'] == DATASET)
        metric_names = {m['name'] for m in entry['metrics']}
        self.assertIn('total', metric_names)
        self.assertIn('group_count', metric_names)

    def test_a_provider_that_never_opted_in_is_not_listed(self):
        with mock.patch.dict(PROVIDERS, {_UndeclaredProvider.key: _UndeclaredProvider}):
            response = self.datasets_response(self.context())
            listed = {row['dataset'] for row in response.data['datasets']}
            self.assertNotIn(_UndeclaredProvider.key, listed)

    def test_someone_without_the_permission_sees_no_datasets(self):
        response = self.datasets_response(
            self.context(is_superuser=False, permissions=frozenset()))
        self.assertEqual(response.data['datasets'], [])


class QueryScopeTests(AIAccessBase):

    def test_the_governed_provider_answers_through_this_endpoint(self):
        self._voucher('GJ-2026-000009', __import__('datetime').date(2026, 5, 1),
                      [(self.bank, '100', '0')])

        response = self.query_response(self.context())

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['service'], 'erp')
        groups = {g['key']: g for g in response.data['data']['groups']}
        self.assertIn('ledger_out_of_balance', groups)

    def test_a_dataset_key_that_is_not_declared_is_refused_not_ignored(self):
        with mock.patch.dict(PROVIDERS, {_UndeclaredProvider.key: _UndeclaredProvider}):
            response = self.query_response(self.context(), dataset=_UndeclaredProvider.key)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'BadParameter')

    def test_an_unknown_dataset_name_is_the_same_400_not_a_500(self):
        response = self.query_response(self.context(), dataset='not-a-real-dataset')
        self.assertEqual(response.status_code, 400)

    def test_someone_without_the_permission_is_refused(self):
        response = self.query_response(
            self.context(is_superuser=False, permissions=frozenset()))
        self.assertEqual(response.status_code, 403)


#: The eight finance providers declared for AI access alongside `finance.alerts`
#: this round, and the `ai_list_field` each declares (or `None`).
NEW_FINANCE_DATASETS = {
    'finance.cashflow': None,
    'finance.cashflow_series': None,
    'finance.cash_position': 'rows',
    'finance.cash_forecast': None,
    'finance.margins': 'expense_mix',
    'finance.ap_ageing': 'suppliers',
    'finance.ar_by_party': 'rows',
    'finance.budget_variance': 'by_project',
    # The statement totals `analytics.finance.ledger` adds for typed questions.
    'finance.position': None,
    'finance.performance': None,
    'finance.party_balances': 'rows',
    # `finance.account_balance` is not here: it cannot answer without an
    # `account`, so `test_finance_ledger.py` covers it with one.
}


class NewFinanceDatasetTests(AIAccessBase):
    """Every finance dataset declared this round is listed and answers a real
    query -- against `LedgerFixture`'s minimal ledger, so most of them answer
    through their own `guard()`/`unavailable()` path rather than a populated
    one; the point is that each one is reachable and shaped correctly, not
    that every widget has data to show on this fixture."""

    def test_each_new_dataset_is_listed(self):
        response = self.datasets_response(self.context())
        listed = {row['dataset'] for row in response.data['datasets']}

        for dataset in NEW_FINANCE_DATASETS:
            with self.subTest(dataset=dataset):
                self.assertIn(dataset, listed)

    def test_each_new_dataset_answers_a_real_query(self):
        for dataset, list_field in NEW_FINANCE_DATASETS.items():
            with self.subTest(dataset=dataset):
                response = self.query_response(self.context(), dataset=dataset)

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data['service'], 'erp')
                self.assertEqual(PROVIDERS[dataset].ai_list_field, list_field)

    def test_each_new_dataset_is_refused_without_its_permission(self):
        for dataset in NEW_FINANCE_DATASETS:
            with self.subTest(dataset=dataset):
                response = self.query_response(
                    self.context(is_superuser=False, permissions=frozenset()),
                    dataset=dataset)
                self.assertEqual(response.status_code, 403)


class QueryLimitTests(AIAccessBase):

    def test_limit_truncates_the_declared_list_field(self):
        import datetime as dt
        self._voucher('GJ-2026-000009', dt.date(2026, 5, 1), [(self.bank, '100', '0')])
        self._voucher('GJ-2026-000004', dt.date(2026, 2, 1),
                      [(self.rent, '50', '0'), (self.payable, '0', '50')],
                      status='DRAFT')

        full = self.query_response(self.context())
        self.assertGreaterEqual(len(full.data['data']['groups']), 2)

        truncated = self.query_response(self.context(), limit='1')
        self.assertEqual(len(truncated.data['data']['groups']), 1)
        self.assertTrue(truncated.data['meta']['truncated'])
        # The summary metrics describe the whole answer, not the truncated page.
        self.assertEqual(truncated.data['data']['total'], full.data['data']['total'])
