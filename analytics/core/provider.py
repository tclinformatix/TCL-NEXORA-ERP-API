"""
The provider base class and registry.

The ERP twin of `TCL HRM API/dashboard/core/provider.py`. A provider is one
widget's worth of data: it takes an `ERPAnalyticsContext` and returns a dict. It
declares, as class attributes, three things the rest of the system reads rather
than re-deriving:

  * `requires` -- the (feature, action) pairs that grant access;
  * `cache_domains` -- which data it reads, so a write to that data invalidates
    it without anyone maintaining an invalidation list;
  * `cache_ttl` -- how volatile the answer is.

## Why this exists on the ERP side at all

HRM's `catalog.validate()` refuses to check ERP widgets -- an ERP `Widget` that
names a `provider` is an error there, because HRM cannot import ERP's classes.
So the parity HRM enforces for its own tabs (`widget.requires == provider
.requires`) is, across the wire, enforced by nobody. A registry here gives ERP
somewhere to check its own half: `tests/analytics/test_provider_registry.py`
compares each provider's `requires` against the decorator on its view, and a
matching table in HRM's tests pins the third side.

## Two differences from HRM's

**No `ScopeFilter`.** HRM's is 171 lines about employees, departments and
reporting lines. ERP's scope is `scoped_company_ids` plus `GLQuery`, which
already owns ledger scoping -- including the trap that the chart-of-accounts
scope is stamped on BOTH the entry and the account and must be filtered on
both. A ported `ScopeFilter` here would be dead code inviting someone to build
a queryset around `GLQuery` instead of through it.

**No `per_employee`.** No finance widget reads the caller's own record, so the
"per-employee providers may not be cached" rule has nothing to guard. If one
ever does -- an approver's own queue, say -- add the flag back with its
enforcement, do not simply set `cache_ttl = None` and hope.

Providers never touch `request` directly and never format a URL for the
frontend. A provider that needs to link somewhere returns a relative path and
lets the client prefix it.
"""
import logging
from dataclasses import dataclass

from django.utils import timezone

from . import cache as analytics_cache
from .errors import AnalyticsError, ProviderError

logger = logging.getLogger(__name__)

# provider key -> provider class
PROVIDERS = {}


@dataclass(frozen=True)
class AIParam:
    """One parameter an AI-facing provider reads beyond the universal date
    range -- ported from HRM's `dashboard.core.provider.AIParam`, same shape,
    so `ai_access` on this side needs no translation layer.
    """

    name: str
    type: str = 'string'
    choices: tuple = None
    required: bool = False


@dataclass(frozen=True)
class AIMetric:
    """One number in a provider's payload, named for whoever reads the
    response without having read this provider's ``build()`` -- the AI
    service, or a person debugging what it was told.
    """

    name: str
    unit: str = ''
    #: A key into a future glossary, or ``''`` when the name is
    #: self-explanatory (``net_change``, ``closing_cash``).
    definition_key: str = ''


class ImproperlyConfiguredProvider(Exception):
    """A provider is wired wrongly. Raised at import time, never at request time."""


def register(cls):
    """
    Class decorator adding a provider to the registry.

    Duplicate keys raise at import time rather than silently overwriting, so two
    modules cannot both claim `finance.summary` and leave which one wins to
    module import order.
    """
    key = getattr(cls, 'key', None)
    if not key:
        raise ImproperlyConfiguredProvider(f"{cls.__name__} must define a `key`.")
    if key in PROVIDERS and PROVIDERS[key] is not cls:
        raise ImproperlyConfiguredProvider(
            f"Provider key {key!r} is claimed by both "
            f"{PROVIDERS[key].__module__}.{PROVIDERS[key].__name__} and "
            f"{cls.__module__}.{cls.__name__}."
        )
    PROVIDERS[key] = cls
    return cls


class AnalyticsProvider:
    """Base class for every ERP dashboard widget's data."""

    # Dotted identifier, e.g. 'finance.cashflow'. Also the cache key prefix.
    key = None

    # Which tab and widget this feeds. Read by the parity tests.
    tab = None
    widget = None

    # (feature, action) pairs, OR'd. See `ERPAnalyticsContext.has_any`.
    requires = ()

    # Cache policy. `cache_ttl = None` means never cache.
    cache_ttl = analytics_cache.TTL_SERIES
    cache_domains = ()

    # -- AI access (ai_access/), all optional ---------------------------
    #
    # ``None`` means "not exposed to the AI assistant" -- the default, and the
    # only thing that changes what ``ai_access.views`` will serve. Everything
    # below it is metadata for a provider that has opted in; it is never read
    # by this service's own dashboard views, only by ``ai_access``. Ported
    # from HRM's `dashboard.core.provider` -- see
    # docs/claude-tasks/ai-request-understanding/plan.md, Phase 3.
    ai_summary = None
    #: :class:`AIParam` tuple, beyond the date range ``ERPAnalyticsContext``
    #: already resolves for every provider.
    ai_params = ()
    ai_metrics = ()
    #: The key in this provider's ``build()`` output holding its ranked list
    #: (`AlertsProvider`'s ``groups``), if any -- what ``ai_access``'s
    #: ``?limit=`` truncates. ``None`` if this provider has no such list.
    ai_list_field = None

    @classmethod
    def ai_strip(cls, data):
        """Remove anything from this provider's payload that must never
        reach the AI-facing endpoint, even though this service's own client
        needs it. Identity by default; see HRM's twin for when to override.
        """
        return data

    def __init__(self, context):
        self.context = context

    # ------------------------------------------------------------------
    # subclass API

    def build(self):
        """Return this widget's payload as a JSON-serialisable dict."""
        raise NotImplementedError

    # ------------------------------------------------------------------
    # runtime

    def is_permitted(self):
        return self.context.has_any(self.requires) if self.requires else True

    def cache_key(self):
        return analytics_cache.key_for(
            self.key, self.context,
            domains=self.cache_domains, extra=self.cache_extra(),
        )

    def cache_extra(self):
        """
        Extra inputs that change the answer but are not part of the standard key.

        Override in a provider that reads its own query parameters -- a
        breakdown's `?by=`, a drill-down's `?key=`. Forgetting to override this
        makes two different requests share one entry, so anything read from
        `context.request` in `build()` belongs here.
        """
        return None

    def run(self):
        """
        Build the payload, using and populating the cache, and wrap it in the
        freshness envelope every endpoint in both services returns.
        """
        cacheable = self.cache_ttl is not None
        key = self.cache_key() if cacheable else None

        if cacheable and not self.context.refresh:
            cached = analytics_cache.get(key)
            if cached is not None:
                computed_at, data = cached
                return self._envelope(data, source='hit', computed_at=computed_at)

        try:
            data = self.build()
        except AnalyticsError:
            # Deliberate, already carries a safe message and status.
            raise
        except Exception as exc:
            # Everything else is logged in full and reported generically. The
            # old dashboards put `str(e)` in the response body, which leaked
            # table names to anyone who could provoke a failure.
            logger.exception('Analytics provider %s failed', self.key)
            raise ProviderError() from exc

        computed_at = timezone.now().isoformat()
        if cacheable:
            # Written even on a forced refresh: someone who paid for the
            # recomputation should not leave the next caller to pay again.
            analytics_cache.set(key, (computed_at, data), self.cache_ttl)

        return self._envelope(
            data,
            source='bypass' if self.context.refresh else 'miss',
            computed_at=computed_at,
        )

    def _envelope(self, data, source, computed_at):
        """
        The response shape, matching HRM's exactly so the frontend has one
        contract across both hosts -- `useDashboardQuery.normalise` already
        reads it.

        `computed_at` is when the DATA was built, not when the response was
        sent. Reporting "now" on a cache hit would tell the client a
        nine-minute-old number is current, which is the one thing this field
        exists to prevent. `is_stale` is correspondingly false for a live hit:
        entries expire at their TTL, so anything served from cache is within
        its declared freshness window by construction.

        `service` is carried alongside, which HRM's does not need and the ERP
        one does: the client fans out across two hosts and the existing finance
        payloads already announce which answered.
        """
        return {
            'service': 'erp',
            'data': data,
            'computed_at': computed_at,
            # Kept as an alias of `computed_at` for one release: the three
            # pre-provider finance endpoints spelled it `generated_at` and the
            # client still reads either.
            'generated_at': computed_at,
            'is_stale': False,
            'cache': source,
            'meta': {
                'provider': self.key,
                'ttl_seconds': self.cache_ttl,
                'filters_applied': self.context.filters_applied(),
            },
        }


def get_provider(key):
    try:
        return PROVIDERS[key]
    except KeyError:
        raise ImproperlyConfiguredProvider(
            f"No analytics provider registered under {key!r}. "
            f"Is its module imported by `analytics.finance.registry`?"
        )
