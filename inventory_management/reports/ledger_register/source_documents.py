"""
Resolving the source document behind a ledger entry.

The ledger carries a nullable FK per source type rather than a generic link, so
the register has to look across them in a fixed order. Keeping that in one place
means the register, the stock card and the transfer/adjustment reports all name
a document the same way.
"""

SOURCE_FIELDS = (
    ('grn', 'grn_no', 'GRN'),
    ('material_issue', 'issue_no', 'Material Issue'),
    ('stock_transfer', 'transfer_no', 'Stock Transfer'),
    ('stock_adjustment', 'adjustment_no', 'Stock Adjustment'),
    ('opening_stock', 'opening_no', 'Opening Stock'),
)

SELECT_RELATED = tuple(field for field, _, _ in SOURCE_FIELDS) + (
    'item', 'item__base_uom', 'warehouse', 'bin', 'batch', 'journal_entry',
)


def source_document(entry):
    """``(document_no, document_type)`` for a ledger entry, or ``('—', '—')``."""
    for field, number_attr, label in SOURCE_FIELDS:
        document = getattr(entry, field, None)
        if document is not None:
            return getattr(document, number_attr, '') or '—', label
    return '—', '—'


def voucher_no(entry):
    """The GL voucher this movement posted to (``JournalEntry.doc_no``)."""
    journal_entry = getattr(entry, 'journal_entry', None)
    if journal_entry is None:
        return '—'
    return journal_entry.doc_no or journal_entry.reference or str(journal_entry.pk)
