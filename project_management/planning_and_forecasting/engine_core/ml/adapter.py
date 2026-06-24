"""
ML strategy adapter — interface only (NOT IMPLEMENTED YET).

``MLStrategyAdapter`` implements the same ``ForecastStrategy`` interface as the
statistical strategies, so an ML model is a drop-in replacement registered per
``(target, company)`` with ``strategy_code='ml:<name>'``. **There are no ML
dependencies and no inference here** — `predict` raises ``MLNotImplemented`` until a
real artifact loader / inference service is wired. This is the documented seam from
SDD §12: switching statistical→ML needs no schema/API change, just an active
registry row pointing at a working adapter.

When ML is built later, implement `_load_artifact` + `predict` here (or register a
subclass) and produce a ``ForecastOutput`` with SHAP-style attributions populating
the same ``explanation['drivers']`` shape — nothing else in the system changes.
"""

from ..forecasting.forecast_strategy import ForecastStrategy


class MLNotImplemented(NotImplementedError):
    """Raised when an ``ml:<name>`` strategy is invoked but no artifact is wired."""


class MLStrategyAdapter(ForecastStrategy):
    """Placeholder ML strategy. Same interface; not yet functional."""
    code = 'ml:adapter'

    def __init__(self, strategy_code='ml:adapter'):
        self.code = strategy_code
        self.model_name = strategy_code.split(':', 1)[1] if ':' in strategy_code else strategy_code

    def supports(self, target):
        # The seam is target-agnostic; concrete ML strategies declare their target.
        return True

    def predict(self, features, context=None):
        raise MLNotImplemented(
            f"ML strategy '{self.code}' has no artifact/inference wired yet. "
            "ML is a future drop-in (SDD §12); activate a statistical strategy in "
            "ForecastModelRegistry instead.")
