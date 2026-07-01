"""
Phase 10 · Chunk 3 — StrategyResolver.

Reads ``ForecastModelRegistry`` to pick the **active** strategy for a
``(target, company)`` — company override first, then the global default — and
returns the bound ``ForecastStrategy`` instance (statistical now; an ``ml:<name>``
row returns the ML adapter seam). This is the single place the rest of the engine
asks "which model is live for this metric?", so swapping statistical↔ML is a pure
config change with no caller impact.
"""

import logging

from ..models import ForecastModelRegistry
from ..engine_core.forecasting.forecast_strategy import (
    get_forecast_strategy, DEFAULT_STRATEGY_BY_TARGET,
)

logger = logging.getLogger(__name__)


class ResolvedStrategy:
    """A strategy bound to the registry row that selected it (for traceability)."""

    def __init__(self, strategy, registry):
        self.strategy = strategy
        self.registry = registry          # ForecastModelRegistry row or None (built-in default)

    @property
    def strategy_code(self):
        return self.strategy.code

    def predict(self, features, context=None):
        return self.strategy.predict(features, context)


class StrategyResolver:
    """Resolve the active strategy per (target, company)."""

    @staticmethod
    def active_registry(target, company=None):
        """Active row for (target, company) → company override, else global default."""
        qs = ForecastModelRegistry.objects.filter(target=target, is_active=True)
        if company is not None:
            row = qs.filter(company=company).first()
            if row:
                return row
        return qs.filter(company__isnull=True).first()

    @classmethod
    def resolve(cls, target, company=None):
        """
        Return a :class:`ResolvedStrategy` for the target. Falls back to the built-in
        statistical default when no registry row exists (so the engine is usable
        before any seeding). Raises ``KeyError`` only for a truly unknown target.
        """
        registry = cls.active_registry(target, company)
        if registry:
            strategy = get_forecast_strategy(registry.strategy_code)
            return ResolvedStrategy(strategy, registry)
        default_code = DEFAULT_STRATEGY_BY_TARGET.get(target)
        if not default_code:
            raise KeyError(f"No strategy known for target '{target}'.")
        logger.info("No active ForecastModelRegistry for %s/%s — using built-in default %s",
                    target, getattr(company, 'pk', company), default_code)
        return ResolvedStrategy(get_forecast_strategy(default_code), None)
