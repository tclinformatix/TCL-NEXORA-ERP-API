"""
Finance & accounting endpoints.

Three actions, one service, no logic here -- the ledger rules all live in
`accounting.reports.base`, which these read through rather than around.

Gated on `accounting-reports`, the feature the accounting report hub already
carries. Reusing it means anyone who can already run a trial balance can see the
tab that summarises one, and nobody needs a second grant to reach a page whose
every number they could already produce as a PDF.
"""

import logging

from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from permission_manager.decorators import require_hrm_permission

from analytics.core.context import ERPAnalyticsContext
from analytics.core.errors import AnalyticsError, ScopeDenied
from analytics.core.provider import get_provider

from . import registry  # noqa: F401  -- import side effect populates PROVIDERS
from .service import FinanceService

logger = logging.getLogger(__name__)

FEATURE = 'accounting-reports'
FEATURE_CASH = 'cash-management'
FEATURE_PROJECT = 'project-reports'


class FinanceAnalyticsViewSet(viewsets.ViewSet):
    """`/api/analytics/finance/*`"""

    permission_classes = [IsAuthenticated]

    def _service(self, request):
        return FinanceService(ERPAnalyticsContext.build(request))

    def _serve(self, request, method, label):
        try:
            return Response(getattr(self._service(request), method)())
        except AnalyticsError as exc:
            return Response(exc.as_payload(), status=exc.status_code)
        except Exception:
            # Logged in full, reported generically. The old dashboards put
            # `str(e)` in the body, which leaked table names to anyone who could
            # provoke a failure.
            logger.exception('Finance %s failed', label)
            return Response(
                {'error': f'The {label} could not be built.', 'code': 'ProviderError'},
                status=500,
            )

    def _serve_provider(self, request, provider_key, label):
        """
        The provider path: registry lookup, permission re-check, cache, envelope.

        `is_permitted()` runs even though `@require_hrm_permission` already
        gated the action, and it is not redundant. The decorator checks ONE
        pair; a provider's `requires` is a tuple that may be satisfied from
        more than one direction, and it is the same tuple the manifest read
        when it decided to offer the widget. Checking it here is what keeps the
        cache safe: entries are keyed by scope, not by user, which is only
        sound because permission is settled before the cache is touched.
        """
        try:
            context = ERPAnalyticsContext.build(request)
            provider = get_provider(provider_key)(context)
            if not provider.is_permitted():
                raise ScopeDenied('You do not have access to this dashboard widget.')
            return Response(provider.run())
        except AnalyticsError as exc:
            return Response(exc.as_payload(), status=exc.status_code)
        except Exception:
            logger.exception('Finance provider %s failed', provider_key)
            return Response(
                {'error': f'The {label} could not be built.', 'code': 'ProviderError'},
                status=500,
            )

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='summary')
    def summary(self, request):
        """Position, performance and receivables as at a date."""
        return self._serve(request, 'summary', 'financial summary')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='series')
    def series(self, request):
        """Income and expenditure per month across the period."""
        return self._serve(request, 'series', 'financial trend')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='attention')
    def attention(self, request):
        """Ledger work waiting on somebody -- unposted vouchers, first of all."""
        return self._serve(request, 'attention', 'finance attention list')

    # ------------------------------------------------------------------
    # Provider-backed widgets.
    #
    # These go through the registry rather than `FinanceService`, which buys
    # them per-widget caching, domain invalidation and the standard envelope.
    # The three above are being moved across as their own phases land; both
    # paths return the same shape to the client either way.

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='cashflow')
    def cashflow(self, request):
        """Operating, investing and financing, reconciled to the movement in cash."""
        return self._serve_provider(request, 'finance.cashflow', 'cash flow statement')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='cashflow-series')
    def cashflow_series(self, request):
        """The same three sections per bucket, with a running cash balance."""
        return self._serve_provider(
            request, 'finance.cashflow_series', 'cash flow trend')

    # Gated on `cash-management`, not `accounting-reports`: a bank balance is
    # treasury information, and somebody who may run a trial balance is not
    # automatically somebody who may see which account the money sits in.
    @require_hrm_permission(FEATURE_CASH, 'view')
    @action(detail=False, methods=['GET'], url_path='cash-position')
    def cash_position(self, request):
        """GL balance, restricted cash and available funds, per bank account."""
        return self._serve_provider(request, 'finance.cash_position', 'cash position')

    @require_hrm_permission(FEATURE_CASH, 'view')
    @action(detail=False, methods=['GET'], url_path='cash-forecast')
    def cash_forecast(self, request):
        """The most recent generated forecast, read back as it was left."""
        return self._serve_provider(request, 'finance.cash_forecast', 'cash forecast')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='margins')
    def margins(self, request):
        """Net margin always, gross margin when the chart of accounts allows one."""
        return self._serve_provider(request, 'finance.margins', 'margin analysis')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='ap-ageing')
    def ap_ageing(self, request):
        """Invoiced payables and GR-IR, bucketed by age."""
        return self._serve_provider(request, 'finance.ap_ageing', 'payables ageing')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='ar-by-party')
    def ar_by_party(self, request):
        """The AR control balance split by subsidiary entity. Not an ageing."""
        return self._serve_provider(request, 'finance.ar_by_party', 'receivables by party')

    # Gated on `project-reports`, not `accounting-reports`: there is no GL
    # budget in this system, so every figure on this widget is project data and
    # is read from the project budget engine's materialised variance rows.
    @require_hrm_permission(FEATURE_PROJECT, 'view')
    @action(detail=False, methods=['GET'], url_path='budget-variance')
    def budget_variance(self, request):
        """Planned against committed and actual, as at the last budget sync."""
        return self._serve_provider(
            request, 'finance.budget_variance', 'budget variance')

    # The four below are asked for by the assistant rather than drawn by a
    # widget, and take their own window: `fy`, `as_of`, `coa_entity`.
    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='position')
    def position(self, request):
        """Assets, liabilities and completed equity as at a date."""
        return self._serve_provider(request, 'finance.position', 'financial position')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='performance')
    def performance(self, request):
        """Income, expenses and profit for a fiscal year, a range or a day."""
        return self._serve_provider(
            request, 'finance.performance', 'financial performance')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='party-balances')
    def party_balances(self, request):
        """A control account split by supplier, customer, employee or project."""
        return self._serve_provider(
            request, 'finance.party_balances', 'party balances')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='account-balance')
    def account_balance(self, request):
        """One account or ledger head: opening, movement and closing."""
        return self._serve_provider(
            request, 'finance.account_balance', 'account balance')

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='alerts')
    def alerts(self, request):
        """Every derived risk signal on this page, most severe first."""
        return self._serve_provider(request, 'finance.alerts', 'risk alerts')
