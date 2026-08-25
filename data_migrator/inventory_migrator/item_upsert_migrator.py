"""
Wave 3c — Erp.Product → Item.

2013 products for CompanyId = 2, 1892 active, all of type 'R' (raw material).
The source is clean on every required link: no product is missing a
sub-category or a unit, and none points outside the company-2 set.

SKUs are **generated** by ``Item.generate_sku()`` (``{subcategory-code}-001``)
rather than carried over — ``ProductCode`` is populated on all 2013 rows but only
1962 are distinct, and Nexora enforces ``unique(company, sku)``. The old code is
kept on ``Item.description`` and in the mapping, so nothing is lost and the
storekeepers can still search on it.

Stockability lives on the sub-category in the old schema and on the item in
Nexora, so it is carried down: ``IsStockable`` → ``is_stock_item``.
``is_consumable`` stays False — a distinction to be made in Nexora rather than
inferred here.

The old product row has one ``UnitId``; Nexora requires three (base, purchase,
sale). All three are set to the same migrated unit, which is what the old system
effectively meant.
"""
from decimal import Decimal, InvalidOperation

from ..base.mapping_store import is_pending
from ..base.upsert_migrator import SkipRow, UpsertMigrator


class ItemUpsertMigrator(UpsertMigrator):
    module = 'inventory_master'
    entity = 'items'
    # sku is generated once and referenced by every stock document.
    update_exclude = ('created_at', 'sku', 'company')
    hash_exclude = ('ModifiedDate', 'ModifiedBy', 'CreatedDate', 'CreatedBy', 'OrderNo')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from inventory_management.models import Item
        self.model = Item
        self._company = None

    @property
    def company(self):
        if self._company is None:
            self._company = self.config.COMPANY
        return self._company

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        table = self.config.OLD_DB_TABLES['product']
        self.cursor.execute(
            f"SELECT ProductId, ProductCategoryId, ProductSubCategoryId, ProductCode, "
            f"ProductName, ShortName, UnitId, Remarks, OrderNo, IsActive, "
            f"Model, Color, HcCode, PackSize, "
            f"CreatedBy, CreatedDate, ModifiedBy, ModifiedDate "
            f"FROM {table} WHERE CompanyId = ? ORDER BY ProductId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        return [dict(zip(columns, row)) for row in self.cursor.fetchall()]

    def source_pk(self, row):
        return int(row['ProductId'])

    # ---------------------------------------------------------------- payload

    def build_payload(self, row):
        from inventory_management.models import ItemSubCategory, UnitOfMeasure

        name = (row.get('ProductName') or '').strip()
        if not name:
            raise SkipRow('product has no name', product_id=row['ProductId'])

        # -- sub-category -------------------------------------------------
        old_sub_id = row.get('ProductSubCategoryId')
        sub_pk = self.store.get('item_subcategories', old_sub_id) if old_sub_id else None
        if not sub_pk:
            raise SkipRow('sub-category not migrated',
                          subcategory_id=old_sub_id, product_id=row['ProductId'])
        sub_category = None
        if not is_pending(sub_pk):
            sub_category = ItemSubCategory.objects.filter(pk=sub_pk).first()
            if sub_category is None:
                raise SkipRow('sub-category missing from target', subcategory_pk=sub_pk)

        # -- unit ----------------------------------------------------------
        old_unit_id = row.get('UnitId')
        unit_pk = self.store.get('units', old_unit_id) if old_unit_id else None
        if not unit_pk:
            raise SkipRow('unit not migrated',
                          unit_id=old_unit_id, product_id=row['ProductId'])
        unit = None
        if not is_pending(unit_pk):
            unit = UnitOfMeasure.objects.filter(pk=unit_pk).first()
            if unit is None:
                raise SkipRow('unit missing from target', unit_pk=unit_pk)

        stockable = bool(
            self.store.get_extra('item_subcategories', old_sub_id).get('is_stockable')
        )

        return {
            'company': self.company,
            'sub_category': sub_category,
            'name': name[:200],
            'base_uom': unit,
            'purchase_uom': unit,
            'sale_uom': unit,
            'is_stock_item': stockable,
            'is_consumable': False,
            'is_service': False,
            'is_producible': False,
            'is_tool': False,
            'is_batch_tracked': False,
            'is_serial_tracked': False,
            'description': self._description(row),
            'specification': (row.get('Remarks') or '').strip() or None,
            'brand': (row.get('Model') or '').strip()[:150] or None,
            'hs_code': (row.get('HcCode') or '').strip()[:30] or None,
            'weight': self._decimal(row.get('PackSize')),
            'is_active': bool(row.get('IsActive', True)),
        }

    def _description(self, row):
        """
        Carries the old ProductCode. SKUs are regenerated, so this is the only
        place the code your storekeepers know stays searchable — and it is what
        ``locate()`` re-attaches on if the mapping table is ever rebuilt.
        """
        parts = [self._marker(int(row['ProductId']))]
        code = (row.get('ProductCode') or '').strip()
        if code:
            parts.append(f"KGeCom code {code}")
        colour = (row.get('Color') or '').strip()
        if colour:
            parts.append(f"Colour: {colour}")
        return ' '.join(parts)[:1000]

    @staticmethod
    def _marker(old_id):
        return f"[kgecom:{old_id}]"

    @staticmethod
    def _decimal(value):
        if value in (None, ''):
            return None
        try:
            number = Decimal(str(value))
        except (InvalidOperation, ValueError):
            return None
        return number if number > 0 else None

    # ----------------------------------------------------------------- locate

    def locate(self, row, payload):
        """
        Marker match only. 156 product names repeat and 51 ProductCodes repeat,
        so neither is a safe re-attach key — the same trap that merged 50
        accounts in wave 1.
        """
        return self.model.objects.filter(
            company=self.company,
            description__contains=self._marker(int(row['ProductId'])),
        ).first()

    def create(self, row, payload):
        # sku left blank so Item.save() generates {subcategory-code}-nnn
        item = self.model(sku='', **payload)
        item.save()
        return item

    def apply_update(self, obj, payload, changed):
        # description carries the provenance marker; never let an update drop it.
        if 'description' in changed:
            marker = self._marker(int(obj_old_id(obj)))
            if marker not in (payload.get('description') or ''):
                payload = dict(payload)
                payload['description'] = (
                    f"{marker} {payload.get('description') or ''}".strip()[:1000]
                )
        return super().apply_update(obj, payload, changed)

    def extra_for(self, row, obj, payload):
        return {
            'item_uuid': str(obj.pk),
            'sku': obj.sku,
            'old_product_code': (row.get('ProductCode') or '').strip(),
        }


def obj_old_id(obj):
    """Pull the old product id back out of the description marker."""
    for token in (obj.description or '').split():
        if token.startswith('[kgecom:') and token.endswith(']'):
            return token[len('[kgecom:'):-1]
    return ''
