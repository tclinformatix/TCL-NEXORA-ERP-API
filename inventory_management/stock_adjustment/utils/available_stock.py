"""
Available stock guard
=====================
Physical counts and stock adjustments correct stock a warehouse actually holds. An item with
no AVAILABLE quantity there (summed over bins and batches) cannot be counted or adjusted —
otherwise the document saves fine and only fails at approval with "No AVAILABLE stock".

Used by the request-layer utils only; the posting services are unchanged.
"""

from django.db.models import Sum

from inventory_management.models import Item
from inventory_management.stock_management.models import StockStatus, WarehouseStockBalance


def available_quantities(warehouse_id, item_ids=None):
    """{item pk: Σ AVAILABLE quantity} for items holding stock (> 0) in the warehouse."""
    qs = WarehouseStockBalance.objects.filter(
        warehouse_id=warehouse_id, stock_status=StockStatus.AVAILABLE,
    )
    if item_ids is not None:
        qs = qs.filter(item_id__in=list(item_ids))
    rows = qs.values('item_id').annotate(qty=Sum('quantity'))
    return {row['item_id']: row['qty'] for row in rows if row['qty'] and row['qty'] > 0}


def available_items(warehouse_id):
    """Items in stock in the warehouse, for the item pickers."""
    quantities = available_quantities(warehouse_id)
    if not quantities:
        return []
    return [
        {**item, 'available_quantity': quantities[item['id']]}
        for item in Item.objects.filter(pk__in=quantities).order_by('name').values('id', 'sku', 'name')
    ]


def unavailable_items_error(warehouse, items):
    """
    Error message naming every item in ``items`` with no AVAILABLE stock in ``warehouse``,
    or None when all of them are in stock.
    """
    items = [item for item in items if item is not None]
    if not items or warehouse is None:
        return None
    in_stock = available_quantities(warehouse.pk, {item.pk for item in items})
    missing = []
    for item in items:
        if item.pk not in in_stock and item.name not in missing:
            missing.append(item.name)
    if not missing:
        return None
    names = ', '.join(f'"{name}"' for name in missing)
    return (
        f'No AVAILABLE stock for item {names} in warehouse "{warehouse.name}". '
        f'Physical count and stock adjustment are only allowed for items in stock in that warehouse.'
    )
