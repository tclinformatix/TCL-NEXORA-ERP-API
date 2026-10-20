"""
Shared pieces for the two goods-receipt specs.

Both are **document-shaped**: consecutive rows sharing a `GRN Ref` become one
receipt. The header columns therefore repeat on every row of a group, which is what
lets a single flat sheet carry a parent and its lines — and it means two things have
to be handled that a flat spec never faces:

* **Header consistency.** `check_header_consistency` fails a group whose rows
  disagree about, say, the warehouse, instead of silently taking row one's value.
* **Cumulative quantities.** A partial-receipt ceiling is per PO/requisition line,
  but a file can spread one line across several rows. `LineBudget` tracks what the
  file itself has already claimed so the *second* row is the one reported, rather
  than both rows passing and the commit failing.

`GRN Ref` is a grouping label the user invents; the real `grn_no` is generated on
save. That is deliberate — asking a user to predict the receipt number would be
absurd, and the label gives the error report something to point at.
"""
from decimal import Decimal

from accounting.models import Currency

from ....warehouse_management.models import BinLocation, Warehouse
from ...utils.grn_creation_service import (
    GRN_ALLOWED_PO_STATUSES,
    RECEIVABLE_REQUISITION_STATUSES,
)

_ZERO = Decimal('0')

DOCUMENT_KEY = 'grn_ref'


# ── Reference loaders ────────────────────────────────────────────────────────

def load_purchase_orders(ctx):
    """POs this company may still receive against."""
    from procurement.purchase_order.models import PurchaseOrder

    rows = []
    for po in (
        PurchaseOrder.objects
        .filter(company_id=ctx.company_id, status__in=GRN_ALLOWED_PO_STATUSES)
        .select_related('supplier', 'settlement_employee')
        .prefetch_related('shop_bills__supplier')
        .order_by('-created_at')
    ):
        if po.supplier_id:
            who = po.supplier.supplier_name
        else:
            # An employee purchase has no supplier: say who paid and how many shops,
            # so a multi-supplier file can be checked against the right PO.
            shops = list(dict.fromkeys(
                b.supplier.supplier_name for b in po.shop_bills.all()
            ))
            buyer = getattr(po.settlement_employee, 'employee_full_name', 'employee')
            if len(shops) == 1:
                who = f'{shops[0]} (paid by {buyer})'
            else:
                who = f'{len(shops)} local shops (paid by {buyer})'
        rows.append({
            'code': po.po_no,
            'name': f'{who or "—"} · {po.settlement_mode} · {po.status}',
        })
    return rows


def load_po_lines(ctx):
    """
    Receivable PO lines, carrying `po_no` so the dropdown narrows by purchase order.

    The value is the PO's own line number: a PO can list the same item twice, so the
    SKU alone would be ambiguous.
    """
    from procurement.purchase_order.models import PurchaseOrderLineItems

    rows = []
    for (line_no, sku, name, ordered, received, po_no,
         shop, challan_no, invoice_no) in (
        PurchaseOrderLineItems.objects
        .filter(
            purchase_order__company_id=ctx.company_id,
            purchase_order__status__in=GRN_ALLOWED_PO_STATUSES,
        )
        .order_by('purchase_order__po_no', 'line_no')
        .values_list(
            'line_no', 'item__sku', 'item__name',
            'ordered_quantity', 'received_quantity', 'purchase_order__po_no',
            'challan__supplier__supplier_name', 'challan__challan_no', 'challan__invoice_no',
        )
    ):
        remaining = (ordered or _ZERO) - (received or _ZERO)
        if remaining <= _ZERO:
            continue
        # The shop and its document number, so the uploader can see which challan a
        # line belongs to without opening the purchase.
        document = challan_no or invoice_no or ''
        shop_part = f'  [{shop} · {document}]' if shop else ''
        rows.append({
            'code': str(line_no),
            'name': f'{sku} — {name}  (remaining {remaining:g}){shop_part}',
            'po_no': po_no,
            'shop': shop or '',
            'challan_no': document,
        })
    return rows


def load_requisitions(ctx):
    """Requisitions with at least one general-items line still to receive."""
    from django.db.models import F
    from requisition_management.models import Requisition

    receivable = set(
        Requisition.objects
        .filter(
            project__project_type__company_id=ctx.company_id,
            requisition_status__in=RECEIVABLE_REQUISITION_STATUSES,
            line_items__requisition_item_type='GENERAL_ITEMS',
            line_items__received_quantity__lt=F('line_items__requisition_quantity'),
        )
        .values_list('requisition_no', flat=True)
    )
    return [
        {'code': requisition_no, 'name': project or '—'}
        for requisition_no, project in Requisition.objects
        .filter(requisition_no__in=receivable)
        .order_by('-created_at')
        .values_list('requisition_no', 'project__project_name')
    ]


def load_requisition_lines(ctx):
    """
    General-items requisition lines still to receive, keyed by item SKU and
    carrying `requisition_no` for the dependent dropdown.
    """
    from django.db.models import F
    from requisition_management.models import RequisitionLineItem

    rows = []
    for sku, name, wanted, received, requisition_no in (
        RequisitionLineItem.objects
        .filter(
            requisition__project__project_type__company_id=ctx.company_id,
            requisition__requisition_status__in=RECEIVABLE_REQUISITION_STATUSES,
            requisition_item_type='GENERAL_ITEMS',
            received_quantity__lt=F('requisition_quantity'),
        )
        .order_by('requisition__requisition_no', 'requisition_item__sku')
        .values_list(
            'requisition_item__sku', 'requisition_item__name',
            'requisition_quantity', 'received_quantity',
            'requisition__requisition_no',
        )
    ):
        pending = (wanted or _ZERO) - (received or _ZERO)
        rows.append({
            'code': sku,
            'name': f'{name}  (pending {pending:g})',
            'requisition_no': requisition_no,
        })
    return rows


def load_warehouses(ctx):
    return [
        {'code': code, 'name': name}
        for code, name in Warehouse.objects
        .filter(project__project_type__company_id=ctx.company_id, is_active=True)
        .order_by('code')
        .values_list('code', 'name')
    ]


def load_bins(ctx):
    """Bins carry their warehouse code so the dropdown narrows by warehouse."""
    return [
        {'code': code, 'name': name, 'warehouse_code': warehouse_code}
        for code, name, warehouse_code in BinLocation.objects
        .filter(
            warehouse__project__project_type__company_id=ctx.company_id,
            is_active=True,
        )
        .order_by('warehouse__code', 'code')
        .values_list('code', 'name', 'warehouse__code')
    ]


def load_currencies(ctx):
    return [
        {'code': code, 'name': name}
        for code, name in Currency.objects
        .filter(company_id=ctx.company_id)
        .order_by('code')
        .values_list('code', 'name')
    ]


# ── Cached resolution maps ───────────────────────────────────────────────────

def _cached(ctx, key, factory):
    cache = ctx.cache.setdefault('_grn_maps', {})
    if key not in cache:
        cache[key] = factory()
    return cache[key]


def warehouse_map(ctx):
    return _cached(ctx, 'warehouses', lambda: {
        str(warehouse.code).strip().lower(): warehouse
        for warehouse in Warehouse.objects.filter(
            project__project_type__company_id=ctx.company_id,
        )
    })


def bin_map(ctx):
    """Keyed by `(warehouse code, bin code)` — bin codes repeat across warehouses."""
    return _cached(ctx, 'bins', lambda: {
        (
            str(row.warehouse.code).strip().lower(),
            str(row.code).strip().lower(),
        ): row
        for row in BinLocation.objects.select_related('warehouse').filter(
            warehouse__project__project_type__company_id=ctx.company_id,
        )
    })


def currency_map(ctx):
    return _cached(ctx, 'currencies', lambda: {
        str(currency.code).strip().lower(): currency
        for currency in Currency.objects.filter(company_id=ctx.company_id)
    })


def resolve_warehouse(ctx, code, errors, field='warehouse_code', required=True):
    token = str(code or '').strip()
    if not token:
        if required:
            errors.add('Warehouse Code is required.', field)
        return None
    warehouse = warehouse_map(ctx).get(token.lower())
    if warehouse is None:
        errors.add(
            f'Warehouse "{token}" was not found for this company. '
            f'Pick one from the dropdown.',
            field,
        )
    return warehouse


def resolve_bin(ctx, warehouse, code, errors, field='bin_code'):
    """A bin is optional, but a bin from another warehouse is a real mistake."""
    token = str(code or '').strip()
    if not token or warehouse is None:
        return None
    location = bin_map(ctx).get(
        (str(warehouse.code).strip().lower(), token.lower()),
    )
    if location is None:
        errors.add(
            f'Bin "{token}" does not exist in warehouse {warehouse.code}. '
            f'Leave it blank to put away at warehouse level.',
            field,
        )
    return location


def resolve_currency(ctx, code, errors, field='transport_currency_code'):
    token = str(code or '').strip()
    if not token:
        return None
    currency = currency_map(ctx).get(token.lower())
    if currency is None:
        errors.add(
            f'Currency "{token}" was not found for this company.', field,
        )
    return currency


# ── Document-shaped helpers ──────────────────────────────────────────────────
#
# Header consistency across the rows of one document is now declarative — see
# `BulkUploadSpec.document_header_columns` — because QC needed the identical check
# and a second copy of it was the wrong answer.


class LineBudget:
    """
    Tracks how much of each source line a *file* has already claimed.

    Needed because the per-row check can only see what the database knows, and the
    database does not yet know about the other rows of the same upload. Without it,
    two rows each receiving 60 of a remaining 100 both pass validation and the
    commit fails with an error the user never saw coming.
    """

    def __init__(self, remaining_for):
        self._remaining_for = remaining_for
        self._claimed = {}

    def take(self, key, quantity, label, errors, field):
        """Claim `quantity` against `key`; records an error when it overruns."""
        if quantity is None:
            return False
        remaining = self._remaining_for(key)
        if remaining is None:
            return False
        already = self._claimed.get(key, _ZERO)
        if quantity > remaining - already:
            left = remaining - already
            if already:
                errors.add(
                    f'{label}: this file already receives {already:g} of the '
                    f'{remaining:g} outstanding, so only {left:g} is left. '
                    f'Reduce this row or remove the duplicate.',
                    field,
                )
            else:
                errors.add(
                    f'{label}: only {remaining:g} is outstanding.', field,
                )
            return False
        self._claimed[key] = already + quantity
        return True
