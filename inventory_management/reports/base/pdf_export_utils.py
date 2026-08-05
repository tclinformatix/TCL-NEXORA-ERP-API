"""
Re-export shim.

The PDF renderer moved to ``report_engine.pdf_export_utils`` as
``SectionReportPDFExportUtil`` when the inventory report engine was extracted
into a domain-neutral package. Kept here, under the original class name, so
existing imports of this module path keep working.
"""

from report_engine.pdf_export_utils import (  # noqa: F401
    SectionReportPDFExportUtil as InventoryReportPDFExportUtil,
    format_value, GRID_COLOR, BOX_COLOR, BAND_COLOR, HEADER_BG, TOTAL_BG,
)
