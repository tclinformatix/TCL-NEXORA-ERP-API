"""
Re-export shim.

The declarative section spec moved to ``report_engine.sections`` when the
inventory report engine was extracted into a domain-neutral package (so
``requisition_management`` and future modules can share it). Kept here so
existing imports of this module path keep working.
"""

from report_engine.sections import (  # noqa: F401
    FMT_TEXT, FMT_NUMBER, FMT_INT, FMT_MONEY, FMT_PERCENT, FMT_DATE, NUMERIC_FORMATS,
    GROUP_ROW, SUBTOTAL_ROW,
    column, sumif, countif, card, cards_section, info_section,
    breakdown_section, chart, chart_section, table_section, note_section,
    group_row, subtotal_row, is_marker, is_group_row, is_subtotal_row,
    find_detail_section,
)
