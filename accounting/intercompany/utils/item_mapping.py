"""
Seller item → buyer item. Items and units are per company, so the buyer's purchase order needs
the buyer's own item for every seller line:

    1. an IntercompanyItemMap row (buyer unit = the row's unit, else the buyer item's purchase unit)
    2. otherwise the buyer item with exactly the same SKU, whose purchase unit must be the same
       unit (same symbol) as the seller's order unit — quantities are copied, never converted.
"""
from django.core.exceptions import ValidationError


def buyer_item_for(relation, seller_item, seller_uom=None):
    """(buyer item, buyer unit, why-not) — the first two are None when there is no usable match."""
    from inventory_management.models import Item
    row = relation.item_maps.select_related('buyer_item__purchase_uom', 'buyer_uom').filter(
        seller_item=seller_item).first()
    if row is not None:
        return row.buyer_item, row.buyer_uom or row.buyer_item.purchase_uom, ''
    item = (Item.objects.select_related('purchase_uom')
            .filter(company=relation.buyer_company, sku=seller_item.sku).first())
    if item is None:
        return None, None, f'no {relation.buyer_company.company_name} item with SKU {seller_item.sku}'
    if seller_uom is not None and (item.purchase_uom.symbol or '').strip().lower() != (
            seller_uom.symbol or '').strip().lower():
        return None, None, (f'{item.name} is bought in {item.purchase_uom.symbol}, sold in {seller_uom.symbol} '
                            '— add an item map with the buyer unit')
    return item, item.purchase_uom, ''


def map_lines(relation, lines):
    """[(line, buyer item, buyer unit)] for every line, or one ValidationError naming each unmapped line."""
    mapped, problems = [], []
    for line in lines:
        item, uom, why = buyer_item_for(relation, line.item, line.uom)
        if item is None:
            problems.append(f'{line.item.name}: {why}')
        else:
            mapped.append((line, item, uom))
    if problems:
        raise ValidationError('These lines have no buyer item: ' + '; '.join(problems) + '.')
    return mapped
