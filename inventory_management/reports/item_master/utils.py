"""
Masters — Item Catalogue.

An overview of every item catalogued for a company: identity/classification
in one table, stock and physical attributes in a second — split so a
portrait A4 page stays readable instead of one table with 20+ columns.
Free-text fields (description, specification) and the image URL are left
out; they don't fit a columnar layout.
"""

from django.db.models import Count, Q

from inventory_management.models import Item

from ..base import (
    FMT_INT, FMT_NUMBER,
    BaseInventoryReport, breakdown_section, card, cards_section, column,
    countif, fmt_int, fmt_number, info_section, table_section,
)

FLAG_LABELS = (
    ('is_stock_item', 'Stock Item'),
    ('is_consumable', 'Consumable'),
    ('is_service', 'Service'),
    ('is_producible', 'Producible'),
    ('is_tool', 'Tool'),
    ('is_batch_tracked', 'Batch Tracked'),
    ('is_serial_tracked', 'Serial Tracked'),
)


def _flags_text(item):
    labels = [label for field, label in FLAG_LABELS if getattr(item, field)]
    return ', '.join(labels) or '—'


def _dimensions_text(item):
    parts = [item.length, item.width, item.height]
    if all(part is None for part in parts):
        return '—'
    return ' × '.join(fmt_number(part) if part is not None else '—' for part in parts)


def _weight_text(item):
    if item.weight is None:
        return '—'
    symbol = item.weight_uom.symbol if item.weight_uom else ''
    return f'{fmt_number(item.weight)} {symbol}'.strip()


class ItemMasterReport(BaseInventoryReport):

    REPORT_NAME = 'Item Catalogue'
    IS_LANDSCAPE = False
    SHEET_TITLE = 'Items'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        category = self.ctx.resolve_category(params, company)
        search = (params.get('search') or params.get('search_name') or '').strip()

        items = (
            Item.objects.filter(company=company)
            .select_related('sub_category__category', 'base_uom', 'purchase_uom', 'sale_uom',
                            'weight_uom', 'default_warehouse', 'default_tax_code')
        )
        if category:
            items = items.filter(sub_category__category=category)
        if search:
            items = items.filter(Q(name__icontains=search) | Q(sku__icontains=search))
        items = items.order_by('name')

        item_list = list(items)

        catalogue_rows = [{
            'sku': item.sku,
            'name': item.name,
            'category': item.sub_category.category.name,
            'sub_category': item.sub_category.name,
            'base_uom': item.base_uom.symbol,
            'purchase_uom': item.purchase_uom.symbol,
            'sale_uom': item.sale_uom.symbol,
            'brand': item.brand or '—',
            'manufacturer': item.manufacturer or '—',
            'flags': _flags_text(item),
            'default_warehouse': item.default_warehouse.name if item.default_warehouse else '—',
            'status': 'Active' if item.is_active else 'Inactive',
        } for item in item_list]

        attribute_rows = [{
            'sku': item.sku,
            'min_stock_level': item.min_stock_level,
            'reorder_qty': item.reorder_qty,
            'weight': _weight_text(item),
            'dimensions': _dimensions_text(item),
            'barcode': item.barcode or '—',
            'hs_code': item.hs_code or '—',
            'default_tax_code': item.default_tax_code.name if item.default_tax_code else '—',
            'valuation_override': (item.get_valuation_method_override_display()
                                   if item.valuation_method_override else '—'),
        } for item in item_list]

        active_count = sum(1 for item in item_list if item.is_active)
        stock_count = sum(1 for item in item_list if item.is_stock_item)

        category_buckets = {}
        for row in catalogue_rows:
            bucket = category_buckets.setdefault(row['category'], {'category': row['category'], 'items': 0})
            bucket['items'] += 1

        info = {
            'company': company.company_name,
            'item_category': category.name if category else 'All Categories',
            'search': search or '—',
        }

        sections = [
            cards_section([
                card('Total Items', fmt_int(len(item_list)), color='primary', fmt=FMT_INT),
                card('Active Items', fmt_int(active_count), color='success', fmt=FMT_INT),
                card('Stock Items', fmt_int(stock_count), color='info', fmt=FMT_INT),
                card('Categories Covered', fmt_int(len(category_buckets)), color='warning', fmt=FMT_INT),
            ]),
            info_section(info),
            breakdown_section(
                header='Items by Category',
                rows=sorted(category_buckets.values(), key=lambda b: b['items'], reverse=True),
                columns=[
                    column('category', 'Category', width=1.8, excel_width=26),
                    column('items', 'Items', FMT_INT, width=1.0,
                           excel_agg=countif('category', 'category')),
                ],
                totals={'items': 'sum'},
            ),
            table_section(
                header='Item Catalogue',
                columns=[
                    column('sku', 'SKU', width=1.0, excel_width=16),
                    column('name', 'Name', width=1.6, excel_width=26),
                    column('category', 'Category', width=1.2, excel_width=20),
                    column('sub_category', 'Sub-Category', width=1.2, excel_width=20),
                    column('base_uom', 'Base UOM', width=0.6, align='center', excel_width=10),
                    column('purchase_uom', 'Purchase UOM', width=0.7, align='center', excel_width=10),
                    column('sale_uom', 'Sale UOM', width=0.7, align='center', excel_width=10),
                    column('brand', 'Brand', width=1.0, excel_width=16),
                    column('manufacturer', 'Manufacturer', width=1.1, excel_width=18),
                    column('flags', 'Type & Tracking', width=1.8, excel_width=30),
                    column('default_warehouse', 'Default Warehouse', width=1.2, excel_width=20),
                    column('status', 'Status', width=0.7, align='center'),
                ],
                rows=catalogue_rows,
                empty_text='No item configured for this company.',
            ),
            table_section(
                header='Stock & Physical Attributes',
                columns=[
                    column('sku', 'SKU', width=1.0, excel_width=16),
                    column('min_stock_level', 'Min Stock Level', FMT_NUMBER, width=1.1),
                    column('reorder_qty', 'Reorder Qty', FMT_NUMBER, width=1.0),
                    column('weight', 'Weight', width=1.0, excel_width=14),
                    column('dimensions', 'Dimensions (L × W × H)', width=1.4, excel_width=22),
                    column('barcode', 'Barcode', width=1.1, excel_width=16),
                    column('hs_code', 'HS Code', width=0.9, excel_width=12),
                    column('default_tax_code', 'Default Tax Code', width=1.1, excel_width=18),
                    column('valuation_override', 'Valuation Override', width=1.2, excel_width=18),
                ],
                rows=attribute_rows,
                totals={'min_stock_level': 'sum', 'reorder_qty': 'sum'},
                empty_text='No item configured for this company.',
            ),
        ]
        return {'company': company, 'sub_title': 'Master data overview', 'sections': sections}
