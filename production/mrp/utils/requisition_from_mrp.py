"""
A DRAFT requisition for an MRP run's purchase lines. The planner picks the project and cost center each
time (a requisition always belongs to a project); it is submitted for approval in the Requisition module
like any other.

Lines are GENERAL_ITEMS (not tied to a BOQ budget line), in the item's purchase unit when it has one, at
the preferred supplier's last price, else the item's average stock cost.
"""
from decimal import ROUND_UP, Decimal

from django.core.exceptions import ValidationError

ZERO = Decimal('0')
QTY = Decimal('0.001')


def _unit_price(item):
    from django.db.models import Max
    from inventory_management.models import ItemSupplier
    from inventory_management.stock_management.models import WarehouseStockBalance
    supplier = (ItemSupplier.objects.filter(item=item, last_purchase_price__isnull=False)
                .order_by('-is_preferred', '-updated_at').first())
    if supplier is not None:
        return supplier.last_purchase_price
    cost = WarehouseStockBalance.objects.filter(item=item).aggregate(cost=Max('average_unit_cost'))['cost']
    return cost or ZERO


def purchase_quantity(item, base_quantity):
    """``base_quantity`` in the item's purchase unit (rounded up), and that unit."""
    from inventory_management.stock_management.utils.uom_resolver import to_base_quantity
    unit = item.purchase_uom or item.base_uom
    if unit.pk == item.base_uom_id:
        return base_quantity, unit
    per = to_base_quantity(item, Decimal('1'), unit)
    return (base_quantity / per).quantize(QTY, rounding=ROUND_UP), unit


def build_requisition(run, lines, employee, data):
    from requisition_management.models import Requisition, RequisitionLineItem
    project, cost_center, to_store = data.get('project'), data.get('cost_center'), data.get('to_store')
    missing = {k: 'Required.' for k, v in (('project', project), ('cost_center', cost_center),
                                           ('to_store', to_store)) if v is None}
    if missing:
        raise ValidationError(missing)
    requisition = Requisition(
        project=project, cost_center=cost_center, to_store=to_store, from_store=data.get('from_store'),
        priority=data.get('priority') or 'MEDIUM', required_by_date=data.get('required_by_date'),
        description=f'Material shortage from MRP {run.run_no}', remarks=data.get('remarks') or '',
        created_by=employee, requested_by=employee, last_updated_by=employee)
    requisition.save()
    for number, line in enumerate(lines, start=1):
        quantity, unit = purchase_quantity(line.item, line.suggested_quantity)
        RequisitionLineItem(
            requisition=requisition, line_no=number, requisition_item=line.item, requisition_item_type='GENERAL_ITEMS',
            requisition_quantity=quantity, unit=unit, unit_price=_unit_price(line.item),
            requisition_remarks=f'MRP {run.run_no}: short {line.net_shortage} {line.item.base_uom.symbol}').save()
    requisition.calculate_total_amount()
    return requisition
