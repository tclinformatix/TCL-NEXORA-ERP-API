"""
Phase 9 · Part 1 — Report provider registry.

The declarative core of the reporting engine: a single in-memory map of report
``code`` → **provider callable** + catalogue metadata. ``ReportRunner`` resolves a
``ReportDefinition.code`` to its provider here; the data migration that seeds
``ReportDefinition`` rows reads ``iter_definitions()`` so the DB registry and the
code registry stay in lock-step.

A **provider** is a pure-ish function with the signature::

    def provider(params: dict, user_companies: list, request) -> dict:
        return {
            "columns": [{"key": ..., "label": ..., "type": ...}, ...],
            "rows":    [ {col_key: value, ...}, ... ],
            "summary": { ... },          # optional aggregate block
            "meta":    { ... },          # optional (scope, as_of, source_versions)
        }

Providers MUST source every number from an existing engine fact/query service
(``DashboardKPISnapshot``, ``BudgetVariance``, ``ResourceUtilisationFact``,
``engine_core.*`` …) — never re-implement KPI math (SDD §4.2, single source of
truth). They never write models; persistence of the run is the runner's job.

Heavy reports may declare ``heavy=True`` so the runner queues them to Celery.

TODO (later parts): most ``ReportDefinition`` rows are seeded with
``is_active=False`` and no provider yet; register their providers here as each
category lands (Parts 4-6). Keep this docstring's provider contract authoritative.
"""

from dataclasses import dataclass, field
from typing import Callable, Optional


@dataclass(frozen=True)
class ReportSpec:
    """Catalogue metadata for a registered report (mirrors ``ReportDefinition`` columns)."""
    code: str
    title: str
    category: str
    provider: Callable
    description: str = ""
    params_schema: dict = field(default_factory=dict)
    output_formats: tuple = ('json', 'csv', 'xlsx', 'pdf')
    required_permission: Optional[str] = None
    is_scheduleable: bool = True
    heavy: bool = False


# code -> ReportSpec
_REGISTRY: "dict[str, ReportSpec]" = {}


def register(code, title, category, *, description="", params_schema=None,
             output_formats=('json', 'csv', 'xlsx', 'pdf'), required_permission=None,
             is_scheduleable=True, heavy=False):
    """Decorator: register a provider function under ``code`` with its catalogue metadata."""
    def _wrap(fn):
        if code in _REGISTRY:
            raise ValueError(f"Report code '{code}' already registered.")
        _REGISTRY[code] = ReportSpec(
            code=code, title=title, category=category, provider=fn,
            description=description, params_schema=params_schema or {},
            output_formats=tuple(output_formats), required_permission=required_permission,
            is_scheduleable=is_scheduleable, heavy=heavy)
        return fn
    return _wrap


def get_spec(code):
    """Return the ``ReportSpec`` for a code or ``None`` if no provider is registered."""
    return _REGISTRY.get(code)


def get_provider(code):
    """Return the provider callable for a code or ``None``."""
    spec = _REGISTRY.get(code)
    return spec.provider if spec else None


def iter_specs():
    """Iterate all registered specs (used by the seed migration + catalogue sync)."""
    return list(_REGISTRY.values())


def _load_providers():
    """
    Import every provider module so its ``@register`` decorators run. Import-time
    side effects only; safe to call repeatedly (modules are cached). Provider
    modules are added per category in Parts 4-6.
    """
    from .providers import demo  # noqa: F401  (Part 1 sample providers)
    from .providers import executive, planning, progress  # noqa: F401  (Part 4)
    from .providers import financial, resource  # noqa: F401  (Part 5)
    from .providers import risk, quality, forecast, kpi  # noqa: F401  (Part 6)
    from .providers import ai  # noqa: F401  (Phase 10 — AI predictions/insights)


# Ensure providers are registered on first import of the registry.
_load_providers()
