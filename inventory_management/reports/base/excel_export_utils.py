"""
Re-export shim.

The Excel renderer moved to ``report_engine.excel_export_utils`` as
``SectionReportExcelExportUtil`` when the inventory report engine was
extracted into a domain-neutral package. Kept here, under the original class
name, so existing imports of this module path keep working.
"""

from report_engine.excel_export_utils import (  # noqa: F401
    SectionReportExcelExportUtil as InventoryReportExcelExportUtil,
    NUMBER_FORMAT, INT_FORMAT, PERCENT_FORMAT, DATE_FORMAT,
)
