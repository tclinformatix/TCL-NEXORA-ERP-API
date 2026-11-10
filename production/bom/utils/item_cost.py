"""
What one base unit of an item costs today, for BOM cost previews (never for posting — production
documents take the cost the stock engine actually issues at).

Tried in order: the company's average cost of AVAILABLE stock on hand, the cost of the latest stock
receipt, the preferred supplier's last purchase price (converted to the base unit), else zero. The
``source`` says which, so a preview can flag a component it could not price.
"""
from decimal import Decimal

from django.db.models import Sum

ZERO = Decimal('0')

AVERAGE, LAST_RECEIPT, LAST_PURCHASE, NONE = 'average', 'last_receipt', 'last_purchase', 'none'


def current_unit_cost(item):
    """``(unit_cost, source)`` per base unit of ``item`` in its own company."""
    from inventory_management.models import ItemSupplier
    from inventory_management.stock_management.models import (
        InventoryStockLedger, StockStatus, WarehouseStockBalance,
    )
    from inventory_management.stock_management.utils.uom_resolver import to_base_quantity

    on_hand = WarehouseStockBalance.objects.filter(
        company_id=item.company_id, item=item, stock_status=StockStatus.AVAILABLE, quantity__gt=0,
    ).aggregate(q=Sum('quantity'), v=Sum('total_value'))
    if on_hand['q'] and on_hand['v']:
        return on_hand['v'] / on_hand['q'], AVERAGE

    receipt = (InventoryStockLedger.objects
               .filter(company_id=item.company_id, item=item, quantity_in__gt=0, unit_cost__gt=0)
               .order_by('-date', '-created_at').values_list('unit_cost', flat=True).first())
    if receipt:
        return receipt, LAST_RECEIPT

    supplier = (ItemSupplier.objects.filter(item=item, last_purchase_price__gt=0)
                .order_by('-is_preferred', '-updated_at').first())
    if supplier is not None:
        per_purchase_unit = to_base_quantity(item, Decimal('1'), item.purchase_uom) or Decimal('1')
        return supplier.last_purchase_price / per_purchase_unit, LAST_PURCHASE
    return ZERO, NONE
