"""
Re-export shim.

ReportLab chart builders moved to ``report_engine.charts`` when the inventory
report engine was extracted into a domain-neutral package. Kept here so
existing imports of this module path keep working.
"""

from report_engine.charts import (  # noqa: F401
    PALETTE_HEX, PALETTE, ACCENT, STATUS_COLORS, BUILDERS,
    build_donut, build_pie, build_ranked_bar, build_stacked_bar,
    build_grouped_bar, build_line, build_pareto,
)
