"""
C1 — Reorder / Below Minimum Stock.

Answers *"what do I need to buy, how much, and from whom?"*

Shortfall is measured against available-to-promise, not gross on-hand: stock that
is already reserved against open demand cannot cover a new requirement, so
counting it would under-report the shortage. The suggested order quantity is the
larger of the shortfall and the item's reorder quantity, which is how a
reorder-point policy actually behaves.
"""

from django.db.models import Q, Sum, Value
from django.db.models.functions import Coalesce

from inventory_management.models import Item, ItemSupplier
from inventory_management.stock_management.models import StockStatus, WarehouseStockBalance

from ..base import (
    FMT_INT, FMT_MONEY, FMT_NUMBER, BaseInventoryReport, ZERO,
    breakdown_section, card, cards_section, chart, column, countif,
    fmt_int, fmt_number, info_section, note_section, sumif,
    table_section, to_decimal, truthy, vendor_name,
)

NO_VENDOR_LINKED = '— (no vendor linked)'

DETAIL_COLUMNS = [
    column('item_name', 'Item', width=2.0, excel_width=30),
    column('sku', 'SKU', width=1.0, excel_width=16),
    column('category', 'Category', width=1.4, excel_width=22),
    column('uom', 'UoM', width=0.5, align='center', excel_width=8),
    column('on_hand', 'On Hand', FMT_NUMBER, width=1.0),
    column('reserved', 'Reserved', FMT_NUMBER, width=1.0),
    column('available', 'Available (ATP)', FMT_NUMBER, width=1.1,
           formula='={on_hand}-{reserved}'),
    column('min_level', 'Min Level', FMT_NUMBER, width=1.0),
    column('shortfall', 'Shortfall', FMT_NUMBER, width=1.0,
           formula='=MAX(0,{min_level}-{available})'),
    column('reorder_qty', 'Reorder Qty', FMT_NUMBER, width=1.0),
    column('suggested_qty', 'Suggested Order', FMT_NUMBER, width=1.1,
           formula='=MAX({shortfall},{reorder_qty})'),
    column('vendor', 'Preferred Vendor', width=1.7, excel_width=26),
    column('last_price', 'Last Price', FMT_MONEY, width=1.0),
    column('lead_time', 'Lead Time (days)', FMT_INT, width=1.0),
    column('order_value', 'Est. Order Value', FMT_MONEY, width=1.2,
           formula='={suggested_qty}*{last_price}'),
]


class ReorderReport(BaseInventoryReport):

    REPORT_NAME = 'Reorder and Below Minimum Stock'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Reorder'

    @staticmethod
    def _preferred_suppliers(item_ids):
        """
        Preferred vendor per item in one query — falls back to the most recently
        priced vendor when no preferred one is flagged.
        """
        mapping = {}
        links = (ItemSupplier.objects.filter(item_id__in=item_ids)
                 .select_related('supplier')
                 .order_by('item_id', '-is_preferred', '-updated_at'))
        for link in links:
            mapping.setdefault(link.item_id, link)
        return mapping

    def build(self, params):
        company = self.ctx.resolve_company(params)
        warehouse = self.ctx.resolve_warehouse(params, company)
        category = self.ctx.resolve_category(params, company)

        items = (Item.objects.filter(company=company, is_active=True, is_stock_item=True)
                 .select_related('base_uom', 'sub_category__category'))
        if category:
            items = items.filter(sub_category__category=category)
        search = (params.get('search') or '').strip()
        if search:
            items = items.filter(Q(name__icontains=search) | Q(sku__icontains=search))

        balances = WarehouseStockBalance.objects.filter(
            company=company, stock_status=StockStatus.AVAILABLE)
        if warehouse:
            balances = balances.filter(warehouse=warehouse)
        position = {
            row['item_id']: row for row in balances.values('item_id').annotate(
                on_hand=Coalesce(Sum('quantity'), Value(ZERO)),
                reserved=Coalesce(Sum('reserved_quantity'), Value(ZERO)))
        }

        item_list = list(items)
        suppliers = self._preferred_suppliers([item.id for item in item_list])
        include_covered = truthy(params.get('include_covered'))

        rows = []
        for item in item_list:
            snapshot = position.get(item.id, {})
            on_hand = to_decimal(snapshot.get('on_hand'))
            reserved = to_decimal(snapshot.get('reserved'))
            available = on_hand - reserved
            min_level = to_decimal(item.min_stock_level)
            shortfall = max(min_level - available, ZERO)

            # An item at or above its minimum is not a reorder candidate.
            if shortfall <= ZERO and not include_covered:
                continue

            reorder_qty = to_decimal(item.reorder_qty)
            suggested = max(shortfall, reorder_qty)
            link = suppliers.get(item.id)
            last_price = to_decimal(getattr(link, 'last_purchase_price', None))
            rows.append({
                'item_name': item.name,
                'sku': item.sku,
                'category': getattr(getattr(item.sub_category, 'category', None), 'name', '') or '—',
                'uom': getattr(item.base_uom, 'symbol', '') or '',
                'on_hand': on_hand,
                'reserved': reserved,
                'available': available,
                'min_level': min_level,
                'shortfall': shortfall,
                'reorder_qty': reorder_qty,
                'suggested_qty': suggested,
                'vendor': vendor_name(link, default=NO_VENDOR_LINKED),
                'last_price': last_price,
                'lead_time': getattr(link, 'lead_time_days', None) or 0,
                'order_value': suggested * last_price,
                'severity': ('Out of stock' if available <= ZERO
                             else 'Below minimum' if shortfall > ZERO else 'Covered'),
            })

        rows.sort(key=lambda row: to_decimal(row['order_value']), reverse=True)

        order_value = sum((to_decimal(row['order_value']) for row in rows), ZERO)
        out_of_stock = sum(1 for row in rows if row['severity'] == 'Out of stock')
        no_vendor = sum(1 for row in rows if row['vendor'] == NO_VENDOR_LINKED)

        info = {
            'company': company.company_name,
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'item_category': category.name if category else 'All Categories',
            'item_search': search or '—',
            'covered_items': 'Included' if include_covered else 'Excluded',
            'items_to_order': fmt_int(len(rows)),
            'items_out_of_stock': fmt_int(out_of_stock),
            'items_without_vendor': fmt_int(no_vendor),
        }

        sections = [
            cards_section([
                card('Items Below Minimum', fmt_int(len(rows)), color='warning', fmt=FMT_INT),
                card('Out of Stock', fmt_int(out_of_stock), color='danger', fmt=FMT_INT),
                card('Total Shortfall Qty', fmt_number(sum((to_decimal(r['shortfall']) for r in rows), ZERO)),
                     color='info', excel_sum='shortfall'),
                card('Estimated Order Value', fmt_number(order_value),
                     color='primary', excel_sum='order_value'),
            ]),
            info_section(info),
            breakdown_section(
                header='Replenishment by Severity',
                rows=self._roll_up(rows, 'severity'),
                columns=[
                    column('severity', 'Severity', width=1.5, excel_width=22),
                    column('items', 'Items', FMT_INT, width=0.8,
                           excel_agg=countif('severity', 'severity')),
                    column('shortfall', 'Shortfall Qty', FMT_NUMBER, width=1.1),
                    column('order_value', 'Est. Order Value', FMT_MONEY, width=1.3),
                ],
                chart=chart('donut', 'severity', 'order_value', title='Order Value by Severity'),
                share_column='order_value',
                totals={'shortfall': 'sum', 'order_value': 'sum'},
            ),
            breakdown_section(
                header='Replenishment by Category',
                rows=self._roll_up(rows, 'category'),
                columns=[
                    column('category', 'Category', width=1.7, excel_width=26),
                    column('items', 'Items', FMT_INT, width=0.8,
                           excel_agg=countif('category', 'category')),
                    column('shortfall', 'Shortfall Qty', FMT_NUMBER, width=1.1,
                           excel_agg=sumif('category', 'category', 'shortfall')),
                    column('order_value', 'Est. Order Value', FMT_MONEY, width=1.3,
                           excel_agg=sumif('category', 'category', 'order_value')),
                ],
                chart=chart('bar', 'category', 'order_value', title='Order Value by Category'),
                share_column='order_value',
                totals={'shortfall': 'sum', 'order_value': 'sum'},
            ),
            breakdown_section(
                header='Replenishment by Preferred Vendor',
                rows=self._roll_up(rows, 'vendor'),
                columns=[
                    column('vendor', 'Preferred Vendor', width=2.0, excel_width=30),
                    column('items', 'Items', FMT_INT, width=0.8,
                           excel_agg=countif('vendor', 'vendor')),
                    column('order_value', 'Est. Order Value', FMT_MONEY, width=1.3,
                           excel_agg=sumif('vendor', 'vendor', 'order_value')),
                ],
                chart=chart('bar', 'vendor', 'order_value', title='Order Value by Vendor'),
                share_column='order_value',
                totals={'order_value': 'sum'},
            ),
            table_section(
                header='Reorder List — Detail (highest order value first)',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'on_hand': 'sum', 'reserved': 'sum', 'shortfall': 'sum',
                        'suggested_qty': 'sum', 'order_value': 'sum'},
                empty_text='No item is below its minimum stock level.',
            ),
            note_section(
                'Shortfall is measured against Available-to-Promise (on hand less reserved), not '
                'gross stock — reserved quantity is already committed and cannot cover new demand. '
                'Suggested Order is the greater of the shortfall and the item\'s reorder quantity, '
                'so an order is raised in a sensible lot size rather than the bare gap. Estimated '
                'Order Value uses the preferred vendor\'s last purchase price and is indicative '
                'only — it is not a quoted price. Items with no linked vendor need one before a '
                'purchase order can be raised.',
                header='How the shortfall is calculated',
            ),
        ]

        sub_title = 'Replenishment requirement'
        if warehouse:
            sub_title = f'{warehouse.name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}

    @staticmethod
    def _roll_up(rows, key):
        buckets = {}
        for row in rows:
            entry = buckets.setdefault(row[key], {
                key: row[key], 'items': 0, 'shortfall': ZERO, 'order_value': ZERO})
            entry['items'] += 1
            entry['shortfall'] += to_decimal(row['shortfall'])
            entry['order_value'] += to_decimal(row['order_value'])
        return sorted(buckets.values(), key=lambda entry: entry['order_value'], reverse=True)
