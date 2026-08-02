"""
Bulk upload spec: Item.

This is the spec the dependent-dropdown machinery exists for. The template has both
a Category Code and a Sub-Category Code column, and picking a category **narrows
the sub-category dropdown to that category's children only** — you cannot pick a
sub-category belonging to a different category. See
`bulk_operations/templates_engine/xlsx_builder.py` for how that is done (a sorted
parent→child map sheet plus `OFFSET`/`MATCH`/`COUNTIF`).

Category Code is not actually needed to create the record — a sub-category already
implies its category — but it is what makes the narrowing possible, and it gives us
a cheap consistency check: if the two disagree, that is a copy-paste error worth
reporting rather than silently trusting the sub-category.

Note `is_consumable` is deliberately absent: `ItemCreateSerializer.Meta.fields`
omits it, so offering the column would silently discard whatever the user typed.
"""
from bulk_operations.registry import register_spec
from bulk_operations.spec import (
    KIND_BOOL,
    KIND_CHOICE,
    KIND_DECIMAL,
    KIND_LOOKUP,
    KIND_TEXT,
    BulkUploadSpec,
    ColumnSpec,
    ReferenceSpec,
)

from ....models import ValuationMethods
from ...serializers import ItemCreateSerializer, ItemListSerializer
from . import _lookups

CATEGORY_SHEET = 'Ref - Categories'
SUBCATEGORY_SHEET = 'Ref - Sub-Categories'


class ItemBulkUploadSpec(BulkUploadSpec):
    key = 'item'
    feature = 'item'
    label = 'Item'
    description = 'Create items. Picking a category narrows the sub-category list.'

    instructions = (
        'One row per item. The SKU is generated automatically.',
        'Pick the Category Code first — the Sub-Category dropdown then shows only '
        'that category\'s sub-categories.',
        'At least one of Stock Item / Service / Producible / Tool must be Yes.',
        'An item cannot be both a Stock Item and a Service.',
        'UoM columns take the unit SYMBOL (e.g. KG), listed on "Ref - UoM".',
    )

    needs_sequence_lock = True

    columns = (
        # ── Identity ─────────────────────────────────────────────────────────
        ColumnSpec(
            'category_code', 'Category Code', KIND_LOOKUP, required=True,
            reference='categories', width=18,
            help_text='Pick the category first; it filters the sub-category list.',
        ),
        ColumnSpec(
            'sub_category_code', 'Sub-Category Code', KIND_LOOKUP, required=True,
            reference='subcategories', depends_on='category_code', width=22,
            help_text='Only sub-categories of the chosen category are offered.',
        ),
        ColumnSpec(
            # Blank means the value beside it did not resolve — see the same
            # column on `item_subcategory`. Column A of the reference sheet is the
            # dropdown label, C is the name.
            'sub_category_name_display', 'Sub-Category Name (auto)', computed=True,
            width=24,
            formula=(
                f"=IFERROR(VLOOKUP(B{{row}},'{SUBCATEGORY_SHEET}'!$A:$C,3,FALSE),\"\")"
            ),
        ),
        ColumnSpec('name', 'Name', KIND_TEXT, required=True, width=32),

        # ── Units ────────────────────────────────────────────────────────────
        ColumnSpec('base_uom_code', 'Base UoM', KIND_LOOKUP, required=True,
                   reference='uoms', width=14,
                   help_text='The stock-keeping unit. Ledger quantities use this.'),
        ColumnSpec('purchase_uom_code', 'Purchase UoM', KIND_LOOKUP, required=True,
                   reference='uoms', width=14),
        ColumnSpec('sale_uom_code', 'Sale UoM', KIND_LOOKUP, required=True,
                   reference='uoms', width=14),

        # ── Type flags ───────────────────────────────────────────────────────
        ColumnSpec('is_stock_item', 'Stock Item', KIND_BOOL, width=12, default=False),
        ColumnSpec('is_service', 'Service', KIND_BOOL, width=12, default=False),
        ColumnSpec('is_producible', 'Producible', KIND_BOOL, width=12, default=False),
        ColumnSpec('is_tool', 'Tool', KIND_BOOL, width=12, default=False),

        # ── Stock control ────────────────────────────────────────────────────
        ColumnSpec('min_stock_level', 'Min Stock Level', KIND_DECIMAL, width=16,
                   default=0),
        ColumnSpec('reorder_qty', 'Reorder Qty', KIND_DECIMAL, width=14, default=0),
        ColumnSpec('is_batch_tracked', 'Batch Tracked', KIND_BOOL, width=14,
                   default=False),
        ColumnSpec('is_serial_tracked', 'Serial Tracked', KIND_BOOL, width=14,
                   default=False),

        # ── Descriptive ──────────────────────────────────────────────────────
        ColumnSpec('barcode', 'Barcode', KIND_TEXT, width=18),
        ColumnSpec('brand', 'Brand', KIND_TEXT, width=18),
        ColumnSpec('manufacturer', 'Manufacturer', KIND_TEXT, width=22),
        ColumnSpec('description', 'Description', KIND_TEXT, width=32),
        ColumnSpec('specification', 'Specification', KIND_TEXT, width=32),

        # ── Dimensions ───────────────────────────────────────────────────────
        ColumnSpec('weight', 'Weight', KIND_DECIMAL, width=12),
        ColumnSpec('weight_uom_code', 'Weight UoM', KIND_LOOKUP, reference='uoms',
                   width=14),
        ColumnSpec('length', 'Length', KIND_DECIMAL, width=12),
        ColumnSpec('width', 'Width', KIND_DECIMAL, width=12),
        ColumnSpec('height', 'Height', KIND_DECIMAL, width=12),

        # ── Commercial ───────────────────────────────────────────────────────
        ColumnSpec('hs_code', 'HS Code', KIND_TEXT, width=14),
        ColumnSpec('default_tax_code_code', 'Default Tax Code', KIND_LOOKUP,
                   reference='tax_codes', width=18),
        ColumnSpec('default_warehouse_code', 'Default Warehouse', KIND_LOOKUP,
                   reference='warehouses', width=20),
        ColumnSpec(
            'valuation_method_override', 'Valuation Override', KIND_CHOICE,
            choices=tuple(value for value, _label in ValuationMethods.choices),
            width=20,
            help_text='Leave blank to inherit the category\'s valuation method.',
        ),
        ColumnSpec('is_active', 'Active', KIND_BOOL, width=12, default=True),
    )

    references = (
        ReferenceSpec('categories', CATEGORY_SHEET, _lookups.load_categories),
        ReferenceSpec(
            'subcategories', SUBCATEGORY_SHEET, _lookups.load_subcategories,
            columns=('code', 'name'), parent_field='category_code',
        ),
        ReferenceSpec('uoms', 'Ref - UoM', _lookups.load_uoms),
        ReferenceSpec('tax_codes', 'Ref - Tax Codes', _lookups.load_tax_codes),
        ReferenceSpec('warehouses', 'Ref - Warehouses', _lookups.load_warehouses),
    )

    unique_within_file = (('sub_category_code', 'name'),)

    def sample_row(self, ctx):
        subcategories = _lookups.load_subcategories(ctx)
        uoms = _lookups.load_uoms(ctx)
        first = subcategories[0] if subcategories else {}
        unit = uoms[0]['code'] if uoms else 'EA'
        return {
            'category_code': first.get('category_code', 'IC-001'),
            'sub_category_code': first.get('code', 'IC-001-IS-001'),
            'name': 'Copper Cable 2.5mm',
            'base_uom_code': unit,
            'purchase_uom_code': unit,
            'sale_uom_code': unit,
            'is_stock_item': True,
            'min_stock_level': 0,
            'reorder_qty': 0,
            'is_active': True,
        }

    # ── Validation ───────────────────────────────────────────────────────────

    def _resolve(self, ctx, row, errors):
        sub_category = _lookups.resolve(
            _lookups.subcategory_map(ctx), row.get('sub_category_code'),
            'Sub-Category Code', errors, 'sub_category_code', required=True,
        )
        category = _lookups.resolve(
            _lookups.category_map(ctx), row.get('category_code'),
            'Category Code', errors, 'category_code', required=True,
        )

        # The dropdown should have prevented this, but Excel validation can be
        # pasted straight past — and a mismatch means the row is not what the user
        # thinks it is, so it must not be imported on a guess.
        if sub_category is not None and category is not None:
            if sub_category.category_id != category.pk:
                errors.add(
                    f'Sub-Category "{sub_category.code}" belongs to category '
                    f'"{sub_category.category.code}", not "{category.code}". '
                    f'Pick a sub-category of the category on this row.',
                    'sub_category_code',
                )

        uoms = _lookups.uom_map(ctx)
        resolved_uoms = {}
        for key, header, required in (
            ('base_uom_code', 'Base UoM', True),
            ('purchase_uom_code', 'Purchase UoM', True),
            ('sale_uom_code', 'Sale UoM', True),
            ('weight_uom_code', 'Weight UoM', False),
        ):
            resolved_uoms[key] = _lookups.resolve(
                uoms, row.get(key), header, errors, key, required=required,
            )

        tax_code = _lookups.resolve(
            _lookups.tax_code_map(ctx), row.get('default_tax_code_code'),
            'Default Tax Code', errors, 'default_tax_code_code',
        )
        warehouse = _lookups.resolve(
            _lookups.warehouse_map(ctx), row.get('default_warehouse_code'),
            'Default Warehouse', errors, 'default_warehouse_code',
        )

        def pk_or_none(obj):
            return str(obj.pk) if obj is not None else None

        payload = {
            'company': str(ctx.company_id),
            'sub_category': pk_or_none(sub_category),
            'name': row.get('name'),
            'base_uom': pk_or_none(resolved_uoms['base_uom_code']),
            'purchase_uom': pk_or_none(resolved_uoms['purchase_uom_code']),
            'sale_uom': pk_or_none(resolved_uoms['sale_uom_code']),
            'weight_uom': pk_or_none(resolved_uoms['weight_uom_code']),
            'default_tax_code': pk_or_none(tax_code),
            'default_warehouse': pk_or_none(warehouse),
            'is_stock_item': bool(row.get('is_stock_item')),
            'is_service': bool(row.get('is_service')),
            'is_producible': bool(row.get('is_producible')),
            'is_tool': bool(row.get('is_tool')),
            'is_batch_tracked': bool(row.get('is_batch_tracked')),
            'is_serial_tracked': bool(row.get('is_serial_tracked')),
            'min_stock_level': row.get('min_stock_level') or 0,
            'reorder_qty': row.get('reorder_qty') or 0,
            'is_active': True if row.get('is_active') is None else row.get('is_active'),
        }
        for optional in ('barcode', 'brand', 'manufacturer', 'description',
                         'specification', 'hs_code', 'weight', 'length', 'width',
                         'height', 'valuation_method_override'):
            value = row.get(optional)
            if value not in (None, ''):
                payload[optional] = value

        return payload, sub_category

    def validate_row(self, ctx, row, errors):
        payload, _sub_category = self._resolve(ctx, row, errors)
        if errors:
            return row
        serializer = ItemCreateSerializer(data=payload)
        if not serializer.is_valid():
            errors.extend_from_serializer(serializer.errors)
        return row

    # ── Commit ───────────────────────────────────────────────────────────────

    def commit_row(self, ctx, normalized):
        from bulk_operations.spec import RowErrors

        errors = RowErrors()
        payload, sub_category = self._resolve(ctx, normalized, errors)
        if errors:
            raise ValueError(errors[0]['message'])

        serializer = ItemCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)

        # `Item.generate_sku()` scans every sibling item *and* does a global SKU
        # existence check on each save — quadratic over an import. Allocate here and
        # let save() skip it entirely.
        sku = _lookups.allocate_item_sku(ctx, sub_category)
        instance = serializer.save(sku=sku)

        from bulk_operations.utils.audit import log_bulk_action

        log_bulk_action(
            ctx.job, 'CREATE', instance,
            changes={'created': ItemListSerializer(instance).data},
            operation='Item created via bulk upload',
        )
        return instance, f'{instance.sku} — {instance.name}'


item_bulk_spec = register_spec(ItemBulkUploadSpec())
