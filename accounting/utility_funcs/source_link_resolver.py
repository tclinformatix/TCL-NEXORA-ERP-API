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
    'cheque': {
        'label': 'Cheque',
        # The cheque register has no dedicated detail page; `openChequeId` deep-links the
        # row's detail modal on the register (mirrors `openDepositSlipId`).
        'route': 'accounting/cheque-management?company={company_id}&tab=register&openChequeId={id}',
        'doc_attrs': ('cheque_number',),
    },
    'purchaseorder': {
        'label': 'Purchase Order',
        'route': 'procurement-management/purchase-order/{id}?company_id={company_id}',
        'doc_attrs': ('po_no',),
    },
    'materialissue': {
        'label': 'Material Issue',
        'route': 'inventory-management/material-issue/{id}?company_id={company_id}',
        'doc_attrs': ('issue_no',),
    },
    'stocktransfer': {
        'label': 'Stock Transfer',
        'route': 'inventory-management/stock-transfer/{id}?company_id={company_id}',
        'doc_attrs': ('transfer_no',),
    },
    'requisition': {
        'label': 'Requisition',
        'route': 'requisition-management/requisition-details/{id}?company={company_id}',
        'doc_attrs': ('requisition_no',),
    },
}


def _clean_pk(external_id):
    """Strip the bookkeeping decoration off an `external_id` to get the source PK.

    `JournalEntry.external_id` is the GenericForeignKey's fk_field AND unique=True. Services
    that post more than one voucher per source document therefore tag the id to stay unique —
    `PAY:<pk>`, `RCP:<pk>`, `BTX:<pk>`, `CHQISS:<pk>`, and a `#n` suffix on re-posts. The GFK
    cannot resolve those, so we recover the bare PK here instead.
    """
    raw = str(external_id or '')
    if ':' in raw:
        raw = raw.rsplit(':', 1)[1]
    if '#' in raw:
        raw = raw.split('#', 1)[0]
    return raw


def _load_source(ct, external_id, entry=None):
    """Best-effort load of the source object, tolerating tagged external_ids."""
    if entry is not None:
        try:
            obj = entry.external_object   # fast path: untagged id, GFK resolves directly
            if obj is not None:
                return obj
        except Exception:
            pass
    model = ct.model_class() if ct else None
    if model is None:
        return None
    try:
        return model.objects.filter(pk=_clean_pk(external_id)).first()
    except Exception:
        return None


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
    obj = _load_source(ct, entry.external_id, entry)
    # Route/id must use the bare PK — a tagged external_id would build a dead link.
    return _descriptor(model_key, _clean_pk(entry.external_id), company_id, obj=obj)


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
    obj = _load_source(ct, entry.external_id, entry)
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
        # A general-items GRN has no PO — it links straight to the demand requisition.
        requisition = getattr(obj, 'requisition', None)
        if requisition is not None and getattr(requisition, 'pk', None):
            desc = _descriptor('requisition', requisition.pk, company_id, obj=requisition)
            if desc:
                related.append(desc)

    # Payment / Receipt settled by cheque -> link to the cheque instrument, so the voucher
    # names the actual cheque and not just the payment document.
    if model_key in ('payment', 'receipt'):
        cheque = getattr(obj, 'cheque', None) or getattr(obj, 'incoming_cheque', None)
        if cheque is not None and getattr(cheque, 'pk', None):
            desc = _descriptor('cheque', cheque.pk, company_id, obj=cheque)
            if desc:
                related.append(desc)

    # Stock Transfer -> the demand requisition it fulfils (if any), plus the GRN(s) and
    # PO(s) the transferred stock traces back to via each line's receipt provenance.
    if model_key == 'stocktransfer':
        requisition = getattr(obj, 'requisition', None)
        if requisition is not None and getattr(requisition, 'pk', None):
            desc = _descriptor('requisition', requisition.pk, company_id, obj=requisition)
            if desc:
                related.append(desc)
        seen_grn, seen_po = set(), set()
        try:
            lines = obj.line_items.select_related(
                'grn_line__grn', 'purchase_order_line__purchase_order',
            ).all()
        except Exception:
            lines = []
        for line in lines:
            grn_line = getattr(line, 'grn_line', None)
            grn = getattr(grn_line, 'grn', None) if grn_line else None
            if grn is not None and getattr(grn, 'pk', None) and grn.pk not in seen_grn:
                seen_grn.add(grn.pk)
                desc = _descriptor('goodsreceiptnote', grn.pk, company_id, obj=grn)
                if desc:
                    related.append(desc)
            po_line = getattr(line, 'purchase_order_line', None)
            po = getattr(po_line, 'purchase_order', None) if po_line else None
            if po is not None and getattr(po, 'pk', None) and po.pk not in seen_po:
                seen_po.add(po.pk)
                desc = _descriptor('purchaseorder', po.pk, company_id, obj=po)
                if desc:
                    related.append(desc)

    return related
