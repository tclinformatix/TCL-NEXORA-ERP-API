"""
Domain-neutral section-spec report engine.

Originally built inside ``inventory_management.reports.base`` for the 27
inventory reports; extracted here so any module (inventory, requisition, ...)
can render the same three ways — JSON preview, ReportLab PDF, live-formula
openpyxl Excel — from the same declarative section spec.

A domain module supplies its own request-scoped context class (company
resolution, filter parsing) and a ``REPORT_FEATURE`` permission name; this
package supplies everything else: the section constructors, chart builders,
PDF-safe text handling, and the two renderers.
"""
