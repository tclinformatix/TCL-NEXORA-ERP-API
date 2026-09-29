"""
The AI assistant's read-only door into `analytics.core`'s governed providers.

The ERP twin of `TCL HRM API/ai_access/views.py`, same shape and same
allowlist rule: `AnalyticsProvider.ai_summary` is `None` by default (see
`analytics.core.provider`), so a provider is only reachable here once someone
has deliberately declared it safe for the assistant to query, however many
permissions the calling employee happens to hold.

**Finance only, for now -- by declaration, not by registry.** `analytics.
inventory` and `analytics.procurement` are ALSO `AnalyticsProvider`
subclasses now (see their `registry.py`), so `_ai_datasets()` would pick one
up the moment it declared `ai_summary`; none has yet. Every provider still
defaults `ai_summary` to `None` (see `analytics.core.provider`), so a
provider is only reachable here once someone has deliberately declared it
safe for the assistant to query, however many permissions the calling
employee holds. See docs/claude-tasks/ai-request-understanding/plan.md, ERP
entry.

Authentication is the ordinary DRF pipeline -- the AI service forwards the
end user's own JWT (or, for this service, resolves it the same way every
other ERP endpoint does), so `request.user` here is the same person whose
dashboard this would otherwise be, and `ERPAnalyticsContext.build` resolves
their real company/location grant exactly as it does for `analytics`'s own
endpoints. There is no separate "AI" identity and no widened scope.
"""
import logging

from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from analytics.core import params as param_utils
from analytics.core.context import ERPAnalyticsContext
from analytics.core.errors import AnalyticsError, BadParameter, ScopeDenied
from analytics.core.provider import PROVIDERS, get_provider
from analytics.finance import registry as finance_registry  # noqa: F401  (import side effect populates PROVIDERS)

logger = logging.getLogger(__name__)


def _ai_datasets():
    """Provider classes explicitly declared safe for the AI assistant.

    Filters `PROVIDERS` by `ai_summary is not None` on every call rather than
    caching the result -- the registry only ever grows at import time (see
    `analytics.core.provider.register`), so this costs nothing that matters
    and never needs invalidating.
    """
    return {key: cls for key, cls in PROVIDERS.items() if cls.ai_summary is not None}


class AIAccessViewSet(viewsets.ViewSet):
    """Two actions: what is there to ask, and asking it.

    No single `@require_hrm_permission` feature gates this viewset,
    deliberately -- the datasets exposed here already span more than one
    feature (`accounting-reports`, `cash-management`, `project-reports`) and
    will span more services later. Permission is decided per dataset, the
    same way `analytics.finance.views` decides per widget: each provider's
    own `requires` is checked by `is_permitted()`, and a dataset the caller
    may not see is omitted rather than flagged.
    """

    permission_classes = [IsAuthenticated]

    def _serve(self, provider_key, context):
        """
        Registry lookup, permission re-check, cache, envelope -- the same
        sequence `FinanceAnalyticsViewSet._serve_provider` runs, inlined here
        because this viewset spans every provider-backed domain, not one.
        """
        try:
            provider = get_provider(provider_key)(context)
            if not provider.is_permitted():
                raise ScopeDenied('You do not have access to this dataset.')
            return Response(provider.run())
        except AnalyticsError as exc:
            return Response(exc.as_payload(), status=exc.status_code)
        except Exception:
            logger.exception('Unhandled failure serving AI-access provider %s', provider_key)
            return Response(
                {'error': 'This dataset could not be built.', 'code': 'ProviderError'},
                status=500,
            )

    @action(detail=False, methods=['GET'], url_path='datasets')
    def datasets(self, request):
        try:
            context = ERPAnalyticsContext.build(request)
        except AnalyticsError as exc:
            return Response(exc.as_payload(), status=exc.status_code)

        entries = []
        for key, provider_cls in _ai_datasets().items():
            provider = provider_cls(context)
            if not provider.is_permitted():
                continue
            entries.append({
                'dataset': key,
                'summary': provider_cls.ai_summary,
                'metrics': [
                    {'name': m.name, 'unit': m.unit, 'definition': m.definition_key}
                    for m in provider_cls.ai_metrics
                ],
                'params': [
                    {'name': p.name, 'type': p.type, 'choices': list(p.choices or ()),
                     'required': p.required}
                    for p in provider_cls.ai_params
                ],
            })
        return Response({'datasets': entries})

    # `methods` here is vestigial -- `ai_access/urls.py` binds this action's
    # HTTP verb directly via `.as_view({'get': 'query'})` rather than a DRF
    # router. Kept in sync with the URLconf by hand; see that file's comment
    # for why GET, not POST.
    @action(detail=False, methods=['GET'], url_path='query')
    def query(self, request):
        ai_datasets = _ai_datasets()
        dataset = param_utils.get_str(request.query_params, 'dataset')

        if not dataset or dataset not in ai_datasets:
            exc = BadParameter(
                f"{dataset!r} is not a dataset this endpoint exposes. "
                f"See GET /api/ai-access/datasets/ for what is available."
            )
            return Response(exc.as_payload(), status=exc.status_code)

        try:
            context = ERPAnalyticsContext.build(request)
        except AnalyticsError as exc:
            return Response(exc.as_payload(), status=exc.status_code)

        response = self._serve(dataset, context)

        # `_serve()` already ran the provider and shaped every failure; this
        # only ever touches a genuine 200. `ai_strip` first, since a provider
        # that redacts something must never have the redacted rows land back
        # in via `?limit=` reordering them into view -- stripping before
        # truncating means truncation always sees the already-safe shape.
        if response.status_code == 200:
            provider_cls = ai_datasets[dataset]
            response.data['data'] = provider_cls.ai_strip(response.data.get('data') or {})

            list_field = provider_cls.ai_list_field
            if list_field:
                try:
                    limit = param_utils.get_int(request.query_params, 'limit')
                except AnalyticsError as exc:
                    return Response(exc.as_payload(), status=exc.status_code)
                if limit is not None:
                    rows = (response.data.get('data') or {}).get(list_field)
                    if isinstance(rows, list) and len(rows) > limit:
                        response.data['data'][list_field] = rows[:limit]
                        response.data.setdefault('meta', {})['truncated'] = True

        return response
