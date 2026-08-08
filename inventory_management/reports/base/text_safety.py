"""
Re-export shim.

``pdf_safe`` / ``escape_markup`` moved to ``report_engine.text_safety`` when the
inventory report engine was extracted into a domain-neutral package. Kept here
because several document-receipt exporters
(``manage_material_recieve.reports.grn_receipt``, ``material_issue.reports.issue_receipt``,
``stock_transfer.reports.transfer_receipt``, ``stock_adjustment.reports.adjustment_receipt``,
``quality_control.reports.qc_receipt``) import this exact module path.
"""

from report_engine.text_safety import (  # noqa: F401
    pdf_safe, escape_markup, unsupported_characters, SUBSTITUTIONS, _encodable, _degrade,
)
