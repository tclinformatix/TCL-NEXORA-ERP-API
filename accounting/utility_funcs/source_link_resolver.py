"""
Source-document link resolver
==============================
Resolves a voucher's originating document (GRN / Vendor Bill / Payment / Receipt /
Debit Note / asset event) into a structured, click-through-able descriptor for the
frontend, so a voucher can link back to where it came from.

A JournalEntry stores its origin generically via `external_model_content_type` +
`external_id` (the source PK). This util turns that into:

    {
        "source_type":    "Goods Receipt Note",
        "source_model":   "goodsreceiptnote",
        "source_id":      "<pk>",
        "source_label":   "GRN-260706-0001",     # human doc no
        "frontend_route": "inventory-management/manage-meterials-received/<pk>?company=<company_id>",
    }

Route templates intentionally mirror the maker-checker routing in
`system_manager/signatory_layer/models.py::NOTIFICATION_APPROVAL_LINK_DICT` so the
frontend paths stay in one mental model.
"""

from __future__ import annotations


# Keyed by ContentType.model (lowercase Django model name).
# {id} and {company_id} are filled at resolve time.
SOURCE_ROUTE_MAP = {
    'goodsreceiptnote': {
        'label': 'Goods Receipt Note',
        'route': 'inventory-management/manage-meterials-received/{id}?company={company_id}',
        'doc_attrs': ('grn_no',),
    },
    'vendorbill': {
        'label': 'Vendor Bill',
        'route': 'procurement-management/vendor-bill/{id}?company={company_id}',
        'doc_attrs': ('bill_no', 'supplier_invoice_no'),
    },
    'payment': {
        'label': 'Payment',
        'route': 'accounting/payment-management/{id}?company={company_id}',
        'doc_attrs': ('payment_no',),
    },
    'receipt': {
        'label': 'Receipt',
        'route': 'accounting/receipt-management/{id}?company={company_id}',
        'doc_attrs': ('receipt_no',),
    },
    'purchasedebitnote': {
        'label': 'Debit Note',
        'route': 'inventory-management/debit-note/{id}?company_id={company_id}',
        'doc_attrs': ('debit_note_no',),
    },
    'purchaseorder': {
        'label': 'Purchase Order',
        'route': 'procurement-management/purchase-order/{id}?company_id={company_id}',
        'doc_attrs': ('po_no',),
    },
}


def _doc_label(obj, doc_attrs, fallback):
    for attr in doc_attrs:
        val = getattr(obj, attr, None)
        if val:
            return str(val)
    return fallback


def _descriptor(model_key, obj_id, company_id, obj=None):
    """Build a single link descriptor from a model key + id (+ optional loaded obj)."""
    cfg = SOURCE_ROUTE_MAP.get(model_key)
    if not cfg:
        return None
    label = _doc_label(obj, cfg['doc_attrs'], str(obj_id)) if obj is not None else str(obj_id)
    route = cfg['route'].format(id=obj_id, company_id=company_id or '')
    return {
        'source_type': cfg['label'],
        'source_model': model_key,
        'source_id': str(obj_id),
        'source_label': label,
        'frontend_route': route,
    }


def resolve_source_document(entry):
    """
    Resolve the primary source document of a voucher (its external_object).
    Returns a descriptor dict or None when the voucher was entered manually.
    """
    ct = entry.external_model_content_type
    if not ct or not entry.external_id:
        return None
    model_key = ct.model
    company_id = getattr(entry.company, 'id', '') or ''
    try:
        obj = entry.external_object  # GenericForeignKey load
    except Exception:
        obj = None
    return _descriptor(model_key, entry.external_id, company_id, obj=obj)


def resolve_related_documents(entry):
    """
    Resolve additional documents related to the voucher's source so the UI can show a
    "Related Documents" panel. For a GRN-origin voucher this surfaces the Purchase Order
    (and could be extended to the requisition / supplier ledger). Best-effort — never
    raises; returns a possibly-empty list.
    """
    related = []
    ct = entry.external_model_content_type
    if not ct or not entry.external_id:
        return related
    company_id = getattr(entry.company, 'id', '') or ''
    try:
        obj = entry.external_object
    except Exception:
        obj = None
    if obj is None:
        return related

    model_key = ct.model

    # GRN / Vendor Bill / Debit Note -> link to the parent Purchase Order.
    if model_key in ('goodsreceiptnote', 'vendorbill', 'purchasedebitnote'):
        po = getattr(obj, 'purchase_order', None)
        if po is not None and getattr(po, 'pk', None):
            desc = _descriptor('purchaseorder', po.pk, company_id, obj=po)
            if desc:
                related.append(desc)

    return related
