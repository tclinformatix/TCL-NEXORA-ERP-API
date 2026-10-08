"""
One place that knows how the procurement domain is actually shaped.

Mirrors ``requisition_management.reports.base.domain`` / ``inventory_management
.reports.base.domain`` — see those modules' docstrings for the pattern. Four
facts here are traps that produce *silently wrong numbers* rather than errors:

1. **``PurchaseOrderLineItems.unit_price`` is stored in the PO's
   ``purchase_currency``, un-normalised.** Comparing or summing it across POs
   is unsafe the moment one PO is in a different currency. Every cross-PO
   value must multiply by ``purchase_order__exchange_rate`` — see
   :func:`line_value_expression`, which mirrors the formula in
   ``procurement.purchase_order.utils.po_analytics_utils._to_base``.

2. **``GoodsReceiptNote`` has no company FK**, and ``purchase_order`` is NULL
   for ``REQUISITION_GENERAL`` receipts (no PO). Scope it by the union of its
   warehouse's two (both nullable) ownership routes and its PO's company —
   never trust one route alone.

3. **``PurchaseOrder.supplier`` is nullable** on the RFQ/CS path before a
   quotation is awarded. Use :func:`vendor_name` rather than assuming
   ``po.supplier.supplier_name`` resolves.

4. **``Requisition.purchase_order_no`` is a documented-stale denormalisation**
   (``requisition_management/utils/procurement_link.py``) — never read it.
   The authoritative link from a requisition line to its PO is always
   ``PurchaseOrderLineItems.tagged_requisition_line``, and it is NULL for a
   direct PO (one raised with no requisition at all,
   ``po_creation_mode='direct'``). Reports that need a project/cost-centre for
   a PO must reach it through that link and explicitly bucket the lines where
   it is absent under :data:`DIRECT_PO_LABEL` rather than silently dropping
   them from a project/cost-centre breakdown.

Reports must scope with :func:`scope_to_company` rather than hand-writing
``filter(company=…)`` / ``filter(...__company=…)``: an unregistered model
raises instead of guessing.
"""

from decimal import Decimal

from django.core.exceptions import FieldDoesNotExist, ImproperlyConfigured
from django.db.models import DecimalField, ExpressionWrapper, F, Q, Value
from django.db.models.functions import Coalesce

from cost_center.models import CostCenter
from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteLineItem,
)
from inventory_management.models import Item, ItemCategory, ItemSubCategory
from inventory_management.warehouse_management.models import Warehouse
from procurement.purchase_order.models import (
    PurchaseOrder, PurchaseOrderLineItems, RequisitionRaisedForPO,
)
from procurement.purchase_order.utils.po_analytics_utils import COMMITTED_PO_STATES  # noqa: F401
from procurement.purchase_payable.models import PurchasePayableLineItem, PurchasePayableRecord
from procurement.quotation.models import RequestForQuotation, SupplierQuotation
from procurement.vendor_bill.models import VendorBill, VendorBillLineItem
from project_management.models import Project, ProjectWorks
from supplier_management.models import Supplier

DIRECT = ('company',)


def via(lookups, relation):
    """The same scope reached through a relation: ``via(PROJECT, 'project')``."""
    return tuple(f'{relation}__{lookup}' for lookup in lookups)


# The sole route from a Project to its company (nullable — see the requisition
# and inventory domain modules' identical trap).
PROJECT = ('project_type__company',)
REQUISITION = via(PROJECT, 'project')
RAISE = via(REQUISITION, 'requisition_no')

# A cost centre belongs to a company either directly (nullable) or through the
# project it was raised for (also nullable) — union both rather than trust one.
COST_CENTER = DIRECT + via(PROJECT, 'cost_center_project')

# A warehouse's two ownership routes (project, cost centre) are both nullable —
# same union as inventory_management / requisition_management's domain module.
WAREHOUSE = ('project__project_type__company', 'cost_center__company')

# GRN carries no company FK at all (trap 2 above).
GRN = via(WAREHOUSE, 'warehouse') + ('purchase_order__company',)

# RequestForQuotation is reached either via the raise -> requisition chain
# (through its own `raised_requisition_for_po` FK — NOT `requisition_no`,
# that field name belongs to RequisitionRaisedForPO itself), or directly via
# `po` once it is linked back to a PO. Both source FKs are nullable XOR.
RFQ = via(RAISE, 'raised_requisition_for_po') + ('po__company',)

#: model -> the lookups whose union scopes it to a company.
COMPANY_LOOKUPS = {
    PurchaseOrder: DIRECT,
    PurchaseOrderLineItems: ('purchase_order__company',),
    RequisitionRaisedForPO: RAISE,
    RequestForQuotation: RFQ,
    SupplierQuotation: via(RFQ, 'rfq'),
    GoodsReceiptNote: GRN,
    GoodsReceiptNoteLineItem: via(GRN, 'grn'),
    VendorBill: DIRECT,
    VendorBillLineItem: ('vendor_bill__company',),
    PurchasePayableRecord: DIRECT,
    PurchasePayableLineItem: ('payable_record__company',),
    Supplier: DIRECT,
    Item: DIRECT,
    ItemCategory: DIRECT,
    ItemSubCategory: ('category__company',),
    Warehouse: WAREHOUSE,
    Project: PROJECT,
    ProjectWorks: via(PROJECT, 'project'),
    CostCenter: COST_CENTER,
}


def company_lookups(model):
    lookups = COMPANY_LOOKUPS.get(model)
    if lookups is None:
        raise ImproperlyConfigured(
            f'{model._meta.label} has no company scope registered in '
            f'procurement.reports.base.domain.COMPANY_LOOKUPS. Add one '
            f'(and confirm it is not a lone nullable route) before reporting on it.')
    return lookups


def company_q(model, company, prefix=''):
    """
    The ``Q`` that scopes ``model`` to ``company``, optionally reached through
    a relation prefix.
    """
    if prefix and not prefix.endswith('__'):
        prefix = f'{prefix}__'
    condition = Q()
    for lookup in company_lookups(model):
        condition |= Q(**{f'{prefix}{lookup}': company})
    return condition


def companies_q(model, companies, prefix=''):
    """
    The ``Q`` that scopes ``model`` to ANY of several companies.

    The reports each answer for one company at a time, because a report has a
    letterhead and a letterhead names one company. The analytics workspace does
    not: a caller granted three companies and filtering none of them is asking
    about all three at once. Rather than let that grow a second, drifting copy
    of the traversal rules, it reaches the same :data:`COMPANY_LOOKUPS` through
    an ``__in``.

    An empty ``companies`` returns a ``Q`` that matches nothing, so a caller
    with no grant gets no rows -- never an unfiltered queryset.
    """
    if prefix and not prefix.endswith('__'):
        prefix = f'{prefix}__'
    if not companies:
        return Q(pk__in=[])
    ids = [getattr(company, 'pk', company) for company in companies]
    condition = Q()
    for lookup in company_lookups(model):
        condition |= Q(**{f'{prefix}{lookup}__in': ids})
    return condition


def scope_to_companies(queryset, companies):
    """:func:`scope_to_company` for several companies -- see :func:`companies_q`."""
    return queryset.filter(companies_q(queryset.model, companies))


def scope_to_company(queryset, company):
    """
    Scope a queryset to a company using the registered rule for its model.

    Every registered lookup is a forward many-to-one traversal, so the OR
    cannot fan a row out into duplicates and no ``distinct()`` is needed.
    """
    return queryset.filter(company_q(queryset.model, company))


# ── currency normalisation (trap 1) ─────────────────────────────────────────

def line_value_expression(qty_field='ordered_quantity', price_field='unit_price',
                          rate_path='purchase_order__exchange_rate'):
    """
    An ``ExpressionWrapper`` for ``qty * unit_price * exchange_rate`` — the
    base-currency value of a PO line, computed in SQL so it can be summed and
    grouped rather than looped over in Python. Mirrors
    ``po_analytics_utils._to_base``.
    """
    return ExpressionWrapper(
        F(qty_field) * F(price_field) * Coalesce(F(rate_path), Value(Decimal('1'))),
        output_field=DecimalField(max_digits=20, decimal_places=3),
    )


def to_base(unit_price, exchange_rate):
    """Python-side equivalent of :func:`line_value_expression` for a single value."""
    rate = exchange_rate or Decimal('1')
    return Decimal(str(unit_price or 0)) * Decimal(str(rate))


# ── nullable-supplier guard (trap 3) ────────────────────────────────────────

NO_VENDOR = '— (vendor unassigned)'

#: An employee-settled purchase has no supplier at all — the buyer paid cash at
#: one or more local shops. At PO level there is nothing single to name, so it
#: reads as this; line level names the actual shop (see :func:`line_vendor_name`).
EMPLOYEE_PURCHASE_VENDOR = '— Local shops (employee purchase)'


def vendor_name(po):
    """The vendor to print for a whole PO, whatever shape that PO is.

    Three cases: a supplier PO names its supplier; an RFQ/CS PO before award has
    none yet (:data:`NO_VENDOR`); an employee-settled purchase never has one, and
    names its shops instead — collapsing to a count past two of them.
    """
    supplier = getattr(po, 'supplier', None)
    name = getattr(supplier, 'supplier_name', None)
    if name:
        return name
    if getattr(po, 'settlement_mode', None) == 'EMPLOYEE':
        names = list(dict.fromkeys(
            b.supplier.supplier_name for b in po.shop_bills.all()
        ))
        if len(names) == 1:
            return names[0]
        if len(names) == 2:
            return ' + '.join(names)
        if names:
            return f'{len(names)} local shops'
        return EMPLOYEE_PURCHASE_VENDOR
    return NO_VENDOR


def line_vendor_name(line):
    """The vendor to attribute ONE PO line to.

    On an employee-settled purchase this is the shop whose bill the line was
    bought under — which is the whole point of the feature: spend and price
    history must land on the shop that actually sold the item, not on a single
    PO-level supplier that does not exist.
    """
    challan = getattr(line, 'challan', None)
    if challan is not None:
        name = getattr(getattr(challan, 'supplier', None), 'supplier_name', None)
        if name:
            return name
    return vendor_name(line.purchase_order)


#: ORM form of :func:`line_vendor_name`, for ``values()`` / ``annotate()``
#: aggregations over PO lines: the line's own shop, else the PO's supplier.
def line_vendor_expression():
    return Coalesce(
        F('challan__supplier__supplier_name'),
        F('purchase_order__supplier__supplier_name'),
    )


#: ORM form for GRN-line-level queries, which reach the shop through the PO line.
def grn_line_vendor_expression():
    return Coalesce(
        F('po_line_item__challan__supplier__supplier_name'),
        F('po_line_item__purchase_order__supplier__supplier_name'),
    )


def vendor_line_filter(vendor):
    """Filtering PO lines by vendor must match the shop as well as the supplier.

    Otherwise a shop's own lines inside an employee purchase are invisible when
    the report is filtered to that vendor.
    """
    return Q(purchase_order__supplier=vendor) | Q(challan__supplier=vendor)


# ── direct-PO bucket (trap 4) ────────────────────────────────────────────────

#: The authoritative Requisition -> PO project path. Never read
#: ``Requisition.purchase_order_no`` (documented-stale) — always traverse this.
PO_PROJECT_PATH = 'tagged_requisition_line__requisition__project'
PO_COST_CENTER_PATH = 'tagged_requisition_line__requisition__cost_center'

DIRECT_PO_LABEL = '— Direct PO (no requisition)'


# ── GenericFK PO approvals ──────────────────────────────────────────────────

def po_signatory_approvals_for(purchase_orders, current_round_only=True):
    """
    The ``ERPSignatoryApproval`` rows for a queryset (or iterable) of purchase
    orders. ``ERPSignatoryApproval`` cannot be scoped by a lookup path — it is
    reached only by filtering on ``(task_content_type, task_object_id)``,
    where ``task_object_id`` is a ``CharField`` holding the stringified UUID.
    Pass ``current_round_only=False`` to see every historical submission round
    via ``all_objects`` (e.g. to detect a rejected-then-resubmitted PO).
    """
    from django.contrib.contenttypes.models import ContentType

    from system_manager.signatory_layer.models import ERPSignatoryApproval

    content_type = ContentType.objects.get_for_model(PurchaseOrder)
    ids = [str(pk) for pk in purchase_orders.values_list('pk', flat=True)]
    manager = ERPSignatoryApproval.objects if current_round_only else ERPSignatoryApproval.all_objects
    return manager.filter(task_content_type=content_type, task_object_id__in=ids)


# ── self-check (called by the report-engine regression test) ────────────────

def validate_company_lookups():
    """
    Prove every registered lookup still resolves against the live model
    metadata, and that no route silently depends on a nullable FK unless the
    model has an alternative route. Returns a list of human-readable problems;
    the regression test compares this against a documented allow-list rather
    than requiring it to be empty (Project/Warehouse/CostCenter's sole or
    partial nullable routes are known and accepted, exactly as in the
    requisition and inventory domain modules).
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
