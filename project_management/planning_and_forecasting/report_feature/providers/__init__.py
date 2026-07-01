"""
Report data-service providers, grouped by catalogue category.

Each module registers its providers with ``report_registry.register`` at import
time. ``report_registry._load_providers`` imports them. A provider reads existing
engine facts/services and returns ``{columns, rows, summary, meta}`` — see
``report_registry`` for the full contract.

TODO (Parts 4-6): add ``executive.py``, ``planning.py``, ``progress.py``,
``financial.py``, ``resource.py``, ``risk.py``, ``quality.py``, ``forecast.py``,
``kpi.py`` and wire them into ``report_registry._load_providers``.
"""
