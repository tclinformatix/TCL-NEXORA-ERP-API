"""
One place that knows how the inventory domain is actually shaped.

Three facts about these models are traps that produce *silently wrong numbers*
rather than errors, and each of them was rediscovered the hard way while
building the first eleven reports:

1. **Not every document carries a company FK, and the obvious route is often
   the wrong one.** ``GoodsReceiptNote`` has none; the shortest path Django
   would find is ``purchase_order__company``, but ``purchase_order`` is NULL on
   requisition-general receipts, so scoping that way drops them without a word.
   ``Warehouse`` has none either, and *both* of its routes (``project`` and
   ``cost_center``) are nullable, so a project-less central warehouse silently
   disappears from every report scoped through ``project`` alone.
   ``QCInspection.company`` exists but is nullable, so ``filter(company=…)``
   quietly loses rows.

2. **A GRN line's item lives in one of two places.** ``GoodsReceiptNoteLineItem.item``
   is populated only for requisition-general lines; a purchase-order line
   resolves its item through ``po_line_item.item``. In the live database 26 of
   27 lines carry NULL there, so reading ``line.item.name`` crashes and
   ``filter(item__…)`` returns almost nothing.

3. **The vendor is called ``supplier``.** ``supplier_management.Vendor`` was
   renamed in place and kept its column names, so a purchase order reaches it
   via ``.supplier`` and the name field is ``supplier_name``.

Rather than record these as folklore, this module makes them unrepeatable:
every company scope is declared once, in a map that
:func:`validate_company_lookups` proves against the live model metadata (a
regression test calls it, so a model change breaks the test rather than a
report), and the two resolution rules are exposed as functions no report needs
to reinvent.

Reports must scope with :func:`scope_to_company` rather than
``filter(company=…)``: an unregistered model raises instead of guessing.
"""

from django.core.exceptions import FieldDoesNotExist, ImproperlyConfigured
from django.db.models import Q

from inventory_management.models import (
    Batch, Item, ItemCategory, ItemSubCategory, ItemSupplier, SerialNumber,
    UnitOfMeasure, UoMConversion,
)
from inventory_management.gl_reconciliation.models import (
    InventoryControlAccount, InventoryGLReconciliation, InventoryReconciliationLine,
)
from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteLineItem,
)
from inventory_management.material_issue.models import MaterialIssue, MaterialIssueLineItem
from inventory_management.opening_stock.models import OpeningStock, OpeningStockLineItem
from inventory_management.quality_control.models import QCInspection, QCInspectionLine
from inventory_management.stock_adjustment.models import (
    PhysicalCount, PhysicalCountLineItem, StockAdjustment, StockAdjustmentLineItem,
    StockAdjustmentReasonAccount,
)
from inventory_management.stock_management.models import (
    InventoryStockLedger, StockCostLayer, StockLedgerSerial, StockReservation,
    WarehouseStockBalance,
)
from inventory_management.stock_transfer.models import StockTransfer, StockTransferLineItem
from inventory_management.warehouse_management.models import BinLocation, Warehouse

DIRECT = ('company',)


def via(lookups, relation):
    """The same scope reached through a relation: ``via(WAREHOUSE, 'warehouse')``."""
    return tuple(f'{relation}__{lookup}' for lookup in lookups)


# A warehouse belongs to a company through its project or its cost centre, and
# both are nullable — so the scope is the union. Ownership is not derivable for
# a warehouse that has neither; :func:`unscoped_warehouses` lists those so the
# gap is visible as data to fix rather than as rows quietly missing.
WAREHOUSE = ('project__project_type__company', 'cost_center__company')

# A GRN is scoped through its (mandatory) warehouse, plus its purchase order
# when there is one — the PO route alone would drop every requisition-general
# receipt, and the warehouse route alone would drop a receipt into an
# unassigned warehouse.
GRN = via(WAREHOUSE, 'warehouse') + ('purchase_order__company',)

#: model -> the lookups whose union scopes it to a company.
COMPANY_LOOKUPS = {
    # Masters
    Item: DIRECT,
    ItemCategory: DIRECT,
    ItemSubCategory: via(DIRECT, 'category'),
    ItemSupplier: via(DIRECT, 'item'),
    UnitOfMeasure: DIRECT,
    UoMConversion: DIRECT,
    Batch: DIRECT,
    SerialNumber: DIRECT,
    Warehouse: WAREHOUSE,
    BinLocation: via(WAREHOUSE, 'warehouse'),

    # Stock spine
    InventoryStockLedger: DIRECT,
    WarehouseStockBalance: DIRECT,
    StockCostLayer: DIRECT,
    StockReservation: DIRECT,
    StockLedgerSerial: via(DIRECT, 'ledger_entry'),

    # Source documents
    GoodsReceiptNote: GRN,
    GoodsReceiptNoteLineItem: via(GRN, 'grn'),
    # QCInspection.company is nullable — fall back to the GRN it inspects.
    QCInspection: DIRECT + via(GRN, 'grn'),
    QCInspectionLine: via(DIRECT + via(GRN, 'grn'), 'qc'),
    MaterialIssue: DIRECT,
    MaterialIssueLineItem: via(DIRECT, 'material_issue'),
    StockTransfer: DIRECT,
    StockTransferLineItem: via(DIRECT, 'stock_transfer'),
    StockAdjustment: DIRECT,
    StockAdjustmentLineItem: via(DIRECT, 'stock_adjustment'),
    StockAdjustmentReasonAccount: DIRECT,
    PhysicalCount: DIRECT,
    PhysicalCountLineItem: via(DIRECT, 'physical_count'),
    OpeningStock: DIRECT,
    OpeningStockLineItem: via(DIRECT, 'opening_stock'),

    # GL reconciliation
    InventoryControlAccount: DIRECT,
    InventoryGLReconciliation: DIRECT,
    InventoryReconciliationLine: via(DIRECT, 'reconciliation'),
}


def company_lookups(model):
    lookups = COMPANY_LOOKUPS.get(model)
    if lookups is None:
        raise ImproperlyConfigured(
            f'{model._meta.label} has no company scope registered in '
            f'inventory_management.reports.base.domain.COMPANY_LOOKUPS. Add one '
            f'(and confirm it is not a nullable route) before reporting on it.')
    return lookups


def company_q(model, company, prefix=''):
    """
    The ``Q`` that scopes ``model`` to ``company``, optionally reached through a
    relation prefix (``company_q(GoodsReceiptNote, c, 'grn')`` from a line).
    """
    if prefix and not prefix.endswith('__'):
        prefix = f'{prefix}__'
    condition = Q()
    for lookup in company_lookups(model):
        condition |= Q(**{f'{prefix}{lookup}': company})
    return condition


def scope_to_company(queryset, company):
    """
    Scope a queryset to a company using the registered rule for its model.

    Deliberately takes no relation prefix: the rule registered for a model is
    already expressed relative to that model, so a prefix here would double the
    traversal (``qc__qc__company``). Reach for :func:`company_q` with an explicit
    model and prefix when you genuinely need to scope across a relation.

    Every lookup is a forward many-to-one traversal, so the OR cannot fan a row
    out into duplicates and no ``distinct()`` is needed.
    """
    return queryset.filter(company_q(queryset.model, company))


def unscoped_warehouses():
    """Warehouses that belong to no company — invisible to every scoped report."""
    return Warehouse.objects.filter(project__isnull=True, cost_center__isnull=True)


# ── GRN line item resolution ────────────────────────────────────────────────

#: Where a GRN line's item can live, in resolution order.
GRN_LINE_ITEM_PATHS = ('item', 'po_line_item__item')

#: ``select_related`` needed before calling :func:`grn_line_item` in a loop.
GRN_LINE_SELECT_RELATED = ('item', 'item__base_uom', 'item__sub_category__category',
                           'po_line_item__item', 'po_line_item__item__base_uom',
                           'po_line_item__item__sub_category__category')


def grn_line_item(line):
    """
    The item a GRN line received.

    Requisition-general lines denormalise it onto the line; purchase-order lines
    leave it NULL and carry it on the PO line. Returns ``None`` for a line that
    genuinely references no stock item.
    """
    return line.item or getattr(getattr(line, 'po_line_item', None), 'item', None)


def grn_line_item_q(suffix='', value=None, prefix='', lookup=''):
    """
    Filter a GRN line by a property of its item, whichever path holds it::

        grn_line_item_q('sub_category__category', category)
        grn_line_item_q('name', term, lookup='icontains')
        grn_line_item_q('sub_category__category', category, prefix='line')

    Both item paths are ORed, so no receipt type is silently excluded.
    """
    if prefix and not prefix.endswith('__'):
        prefix = f'{prefix}__'
    tail = '__'.join(part for part in (suffix, lookup) if part)
    condition = Q()
    for path in GRN_LINE_ITEM_PATHS:
        key = '__'.join(part for part in (f'{prefix}{path}', tail) if part)
        condition |= Q(**{key: value})
    return condition


# ── vendor resolution ───────────────────────────────────────────────────────

#: The FK from a purchase order to ``supplier_management.Vendor``. The model was
#: renamed from ``Supplier`` in place and kept its column names, so the relation
#: is ``supplier`` and the display field is ``supplier_name`` — not ``vendor``.
VENDOR_RELATION = 'supplier'
VENDOR_NAME_FIELD = 'supplier_name'

NO_VENDOR = '— (no purchase order)'


def vendor_of(obj):
    """The Vendor behind a purchase order, GRN or GRN line — ``None`` if there is none."""
    if obj is None:
        return None
    purchase_order = obj
    if not hasattr(obj, VENDOR_RELATION):
        purchase_order = (getattr(obj, 'purchase_order', None)
                          or getattr(getattr(obj, 'grn', None), 'purchase_order', None))
    return getattr(purchase_order, VENDOR_RELATION, None)


def vendor_name(obj, default=NO_VENDOR):
    """Display name of the vendor behind ``obj``, or ``default`` when unsourced.

    An employee-settled purchase has no supplier at all — the buyer paid cash at
    local shops — so the shops are named instead, collapsing to a count past two.
    """
    name = getattr(vendor_of(obj), VENDOR_NAME_FIELD, None)
    if name:
        return name

    purchase_order = obj
    if not hasattr(obj, VENDOR_RELATION):
        purchase_order = (getattr(obj, 'purchase_order', None)
                          or getattr(getattr(obj, 'grn', None), 'purchase_order', None))
    if getattr(purchase_order, 'settlement_mode', None) == 'EMPLOYEE':
        names = list(dict.fromkeys(
            b.supplier.supplier_name for b in purchase_order.shop_bills.all()
        ))
        if len(names) == 1:
            return names[0]
        if len(names) == 2:
            return ' + '.join(names)
        if names:
            return f'{len(names)} local shops'
        return '— Local shops (employee purchase)'
    return default


# ── self-check (called by the report-engine regression test) ────────────────

def validate_company_lookups():
    """
    Prove every registered lookup still resolves against the live model
    metadata, and that no route silently depends on a nullable FK unless the
    model has an alternative route. Returns a list of human-readable problems;
    empty means the map is sound.
    """
    problems = []
    for model, lookups in COMPANY_LOOKUPS.items():
        if not lookups:
            problems.append(f'{model._meta.label}: no lookups declared')
            continue
        for lookup in lookups:
            nullable_hops = []
            current = model
            for part in lookup.split('__'):
                try:
                    field = current._meta.get_field(part)
                except FieldDoesNotExist:
                    problems.append(
                        f'{model._meta.label}: "{lookup}" breaks at "{part}" '
                        f'(no such field on {current._meta.label})')
                    break
                if getattr(field, 'null', False):
                    nullable_hops.append(part)
                related = getattr(field, 'related_model', None)
                if related is None:
                    break
                current = related
            else:
                if current.__name__ != 'CompanyModelSnapShot':
                    problems.append(
                        f'{model._meta.label}: "{lookup}" ends at '
                        f'{current._meta.label}, not CompanyModelSnapShot')
                elif nullable_hops and len(lookups) == 1:
                    problems.append(
                        f'{model._meta.label}: sole route "{lookup}" passes through '
                        f'nullable {nullable_hops} — rows will be dropped silently')
    return problems
