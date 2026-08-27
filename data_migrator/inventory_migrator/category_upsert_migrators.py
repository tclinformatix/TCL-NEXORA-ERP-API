"""
Wave 3b — Erp.ProductCategory → ItemCategory, Erp.ProductSubCategory → ItemSubCategory.

58 categories (35 active) and 285 sub-categories (215 active) for CompanyId = 2.
No orphans: every sub-category's parent exists in the company-2 set.

**GL wiring.** 38 categories carry a clean triple of ``HeadGL`` ids — asset
``1305001001xxx``, income ``3101001002xxx``, expense ``4101001001xxx``, each
named after the category — and all of them resolve against company-2 HeadGL.
Nexora's ``ItemCategory`` has five slots, so per the migration decision:

    inventory_account   ← AccountingHeadId        (the 1305… asset head)
    cogs_account        ← AccountingExpenseHeadId (the 4101… expense head)
    direct_cost_account ← AccountingExpenseHeadId (same — the old system had one)
    adjustment_account  ← AccountingExpenseHeadId (same)
    wip_account         ← left null

WIP is left null deliberately: the old system had no work-in-progress concept, so
inventing an account would fabricate a distinction the source data never made.
With it null, project-tagged issues fall through to ``direct_cost_account``.
``AccountingIncomeHeadId`` has no slot on ItemCategory and is recorded in the
mapping only.

Sub-category names are suffixed where they collide — 10 (category, name) pairs
are duplicated in the source and Nexora has a hard
``UniqueConstraint(['category', 'name'])``.
"""
from ..base.mapping_store import MappingStore, is_pending
from ..base.upsert_migrator import SkipRow, UpsertMigrator

ACCOUNTS_MODULE = 'accounting_foundation'
ACCOUNTS_ENTITY = 'accounts'


class ItemCategoryUpsertMigrator(UpsertMigrator):
    module = 'inventory_master'
    entity = 'item_categories'
    # code is unique per company and embedded in every child code and SKU.
    update_exclude = ('created_at', 'code')
    hash_exclude = ('ModifiedDate', 'ModifiedBy', 'CreatedDate', 'CreatedBy', 'OrderNo')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from inventory_management.models import ItemCategory
        self.model = ItemCategory
        self._company = None
        self._accounts = None

    @property
    def company(self):
        if self._company is None:
            self._company = self.config.COMPANY
        return self._company

    @property
    def accounts(self):
        """Cross-module lookup: old HeadGL.Id → migrated Account."""
        if self._accounts is None:
            self._accounts = MappingStore(ACCOUNTS_MODULE)
            self._accounts.load(ACCOUNTS_ENTITY)
        return self._accounts

    def resolve_account(self, head_id):
        if not head_id or int(head_id) == 0:
            return None
        pk = self.accounts.get(ACCOUNTS_ENTITY, int(head_id))
        if not pk or is_pending(pk):
            return None
        from accounting.models import Account
        return Account.objects.filter(pk=pk).first()

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        table = self.config.OLD_DB_TABLES['product_category']
        self.cursor.execute(
            f"SELECT ProductCategoryId, Name, Code, Remarks, OrderNo, IsActive, "
            f"AccountingHeadId, AccountingIncomeHeadId, AccountingExpenseHeadId, "
            f"CreatedBy, CreatedDate, ModifiedBy, ModifiedDate "
            f"FROM {table} WHERE CompanyId = ? ORDER BY ProductCategoryId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        return [dict(zip(columns, row)) for row in self.cursor.fetchall()]

    def source_pk(self, row):
        return int(row['ProductCategoryId'])

    # ---------------------------------------------------------------- payload

    def build_payload(self, row):
        name = (row.get('Name') or '').strip()
        if not name:
            raise SkipRow('product category has no name',
                          category_id=row['ProductCategoryId'])

        inventory = self.resolve_account(row.get('AccountingHeadId'))
        expense = self.resolve_account(row.get('AccountingExpenseHeadId'))

        if row.get('AccountingHeadId') and int(row['AccountingHeadId']) > 0 \
                and inventory is None:
            self.warn(row, 'inventory GL head did not resolve',
                      head_id=row['AccountingHeadId'], category=name)

        return {
            'company': self.company,
            'name': name[:100],
            'parent': None,          # the old category table is flat
            'valuation_method': 'WEIGHTED_AVG',
            'inventory_account': inventory,
            'cogs_account': expense,
            'direct_cost_account': expense,
            'adjustment_account': expense,
            'wip_account': None,
            'is_active': bool(row.get('IsActive', True)),
            'category_priority': int(row.get('OrderNo') or 0),
        }

    def locate(self, row, payload):
        return self.model.objects.filter(
            company=self.company, code=self._code_for(row)
        ).first()

    def _code_for(self, row):
        """
        Deterministic and collision-free: the old id is in the code, so the two
        categories both named 'Formwork' stay distinct and a re-run re-attaches
        without needing a name match.
        """
        return f"IC-{int(row['ProductCategoryId']):04d}"

    def create(self, row, payload):
        return self.model.objects.create(code=self._code_for(row), **payload)

    def extra_for(self, row, obj, payload):
        return {
            'category_uuid': str(obj.pk),
            'code': obj.code,
            'old_income_head_id': int(row.get('AccountingIncomeHeadId') or 0) or None,
        }


class ItemSubCategoryUpsertMigrator(UpsertMigrator):
    module = 'inventory_master'
    entity = 'item_subcategories'
    update_exclude = ('created_at', 'code', 'category')
    hash_exclude = ('ModifiedDate', 'ModifiedBy', 'CreatedDate', 'CreatedBy', 'OrderNo')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from inventory_management.models import ItemSubCategory
        self.model = ItemSubCategory
        #: old sub-category id -> unique-within-category name
        self._names: dict[int, str] = {}

    def fetch_source(self):
        table = self.config.OLD_DB_TABLES['product_subcategory']
        self.cursor.execute(
            f"SELECT ProductSubCategoryId, ProductCategoryId, Name, Code, Remarks, "
            f"OrderNo, IsStockable, IsActive, CreatedBy, CreatedDate, "
            f"ModifiedBy, ModifiedDate "
            f"FROM {table} WHERE CompanyId = ? ORDER BY ProductSubCategoryId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        rows = [dict(zip(columns, row)) for row in self.cursor.fetchall()]
        self._build_name_map(rows)
        return rows

    def _build_name_map(self, rows):
        """
        Suffix duplicate names, computed over the WHOLE source set up front.

        Nexora enforces ``UniqueConstraint(['category', 'name'])`` and 10 pairs
        collide in the source. Counting lazily inside ``build_payload`` was a
        bug on a partial re-run: rows that take the unchanged-hash fast path
        never call it, so the counter would be empty and the second
        'Exuhst Fan' would drop its '(2)' and collide with the first.
        """
        self._names = {}
        seen: dict[tuple, int] = {}
        for row in rows:
            name = (row.get('Name') or '').strip()
            if not name:
                continue
            key = (int(row['ProductCategoryId']), name.lower())
            count = seen.get(key, 0) + 1
            seen[key] = count
            self._names[int(row['ProductSubCategoryId'])] = (
                name if count == 1 else f"{name} ({count})"
            )[:100]

    def source_pk(self, row):
        return int(row['ProductSubCategoryId'])

    # ------------------------------------------------------------------ names

    def _name_for(self, row):
        """Unique-within-category name, from the map built in ``fetch_source``."""
        sub_id = int(row['ProductSubCategoryId'])
        name = self._names.get(sub_id)
        if not name:
            raise SkipRow('sub-category has no name', subcategory_id=sub_id)
        if name != (row.get('Name') or '').strip():
            self.warn(row, 'duplicate sub-category name suffixed',
                      subcategory_id=sub_id, name=name)
        return name

    # ---------------------------------------------------------------- payload

    def build_payload(self, row):
        from inventory_management.models import ItemCategory

        old_cat_id = row.get('ProductCategoryId')
        cat_pk = self.store.get('item_categories', old_cat_id) if old_cat_id else None
        if not cat_pk:
            raise SkipRow('parent category not migrated',
                          category_id=old_cat_id,
                          subcategory_id=row['ProductSubCategoryId'])

        category = None
        if not is_pending(cat_pk):
            category = ItemCategory.objects.filter(pk=cat_pk).first()
            if category is None:
                raise SkipRow('parent category missing from target', category_pk=cat_pk)

        return {'category': category, 'name': self._name_for(row)}

    def locate(self, row, payload):
        return self.model.objects.filter(code=self._code_for(row)).first()

    def _code_for(self, row):
        return f"IS-{int(row['ProductSubCategoryId']):05d}"

    def create(self, row, payload):
        return self.model.objects.create(code=self._code_for(row), **payload)

    def extra_for(self, row, obj, payload):
        return {
            'subcategory_uuid': str(obj.pk),
            'code': obj.code,
            # Read by the item migrator: Nexora tracks stockability on the item,
            # the old system tracked it on the sub-category.
            'is_stockable': bool(row.get('IsStockable')),
        }
