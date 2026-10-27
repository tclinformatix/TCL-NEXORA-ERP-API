from django.db import models
from accounting.models import Account
from snapshot.models import CompanyModelSnapShot
from supplier_management.models import Supplier
import uuid
from system_manager.utils.model_utils import ModelSettings


class ValuationMethods(models.TextChoices):
    WEIGHTED_AVG = 'WEIGHTED_AVG', 'Weighted Average'
    FIFO = 'FIFO', 'FIFO'

class UnitOfMeasure(models.Model):

    id=models.UUIDField(primary_key=True,null=False,blank=False,default=uuid.uuid4)
    company=models.ForeignKey(CompanyModelSnapShot,null=False,blank=False,on_delete=models.PROTECT)
    name=models.CharField(null=False,blank=False,max_length=100)
    symbol=models.CharField(null=False,blank=False,max_length=100)

    class Meta:
        verbose_name='Unit of Measure'
        # NOTE: name/symbol uniqueness is enforced per-company in the serializer
        # only. A DB unique constraint is intentionally NOT added here because
        # legacy/migrated data contains duplicate UoM names/symbols within a
        # company (e.g. "Box", "kg", "Nos"). Cleaning those requires a
        # destructive UoM-merge that is out of scope for this masters-only
        # enrichment pass — tracked as a separate data-cleanup task.

    def __str__(self):
        return f"{self.symbol} - {self.name}"

class ConversionType(models.TextChoices):
    FACTOR = 'FACTOR', 'Linear factor'
    FORMULA = 'FORMULA', 'Algebraic formula'

class VariableType(models.TextChoices):
    X = 'x','X',
    QTY = 'qty', 'Quantity'
    ITEM_WEIGHT = 'item_weight','Item Weight'
    ITEM_LENGTH = 'item_length', 'Item Length'
    ITEM_WIDTH = 'item_width','Item Width'
    ITEM_HEIGHT= 'item_height', 'Item Height'

class OperatorType(models.TextChoices):
    ADD = '+', 'Addition'
    SUB = '-', 'Subtraction'
    MUL = '*', 'Multiplication'
    DIV = '/', 'Division'
    FLOOR_DIV = '//', 'Floor Division'
    MOD = '%', 'Modulo'
    POW = '**', 'Power'

class AllowedFunctionType(models.TextChoices):
    MIN = 'min', 'Minimum'
    MAX = 'max', 'Maximum'
    ABS = 'abs', 'Absolute Value'
    ROUND = 'round', 'Round'

class UoMConversion(models.Model):
    """
    Reusable conversion between two units of measure within a company.

    Two conversion modes:

      * FACTOR  — the simple, exact linear case: ``qty_to = qty_from * factor``.
                  Inverts exactly via division.
      * FORMULA — a sandboxed algebraic expression for non-linear or
                  item-dependent conversions (e.g. weight↔volume by density).
                  The forward `formula` maps the input quantity ``x`` (plus
                  optional item fields ``item_weight``/``item_length``/
                  ``item_width``/``item_height``) to the converted quantity.
                  Because a non-linear formula cannot be auto-inverted, the
                  reverse direction uses the optional `inverse_formula`.

    Formulas are evaluated by `manage_inventory.utils.uom_formula.evaluate_formula`
    over a whitelisted AST — never Python `eval`. See that module for the grammar.

    Conversions are reusable across items (not item-specific); item fields are
    supplied at conversion time when a formula references them.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False, on_delete=models.PROTECT,
        related_name='uom_conversions',
    )
    from_uom = models.ForeignKey(
        UnitOfMeasure, null=False, blank=False, on_delete=models.PROTECT,
        related_name='conversions_from',
    )
    to_uom = models.ForeignKey(
        UnitOfMeasure, null=False, blank=False, on_delete=models.PROTECT,
        related_name='conversions_to',
    )

    conversion_type = models.CharField(
        max_length=10, choices=ConversionType.choices, default=ConversionType.FACTOR,
    )
    # Used when conversion_type == FACTOR: qty_to = qty_from * factor
    factor = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=1,
        help_text='Linear factor: multiply a quantity in from_uom by this to get the quantity in to_uom.',
    )
    # Used when conversion_type == FORMULA. Forward maps `x` (+ optional item_* vars) → to_uom qty.
    formula = models.CharField(
        max_length=255, null=True, blank=True,
        help_text='Algebraic formula in x (e.g. "x / item_weight"); evaluated safely, no eval.',
    )
    # Optional reverse expression (to_uom qty → from_uom qty) for non-invertible formulas.
    inverse_formula = models.CharField(
        max_length=255, null=True, blank=True,
        help_text='Optional reverse formula in x; required to convert against a non-linear formula.',
    )

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'UoM Conversion'
        verbose_name_plural = 'UoM Conversions'
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'from_uom', 'to_uom'],
                name='uniq_uom_conversion_per_company',
            ),
        ]

    # -- conversion application -------------------------------------------
    def apply(self, qty, item=None):
        """Convert a from_uom quantity into a to_uom quantity (forward)."""
        from decimal import Decimal
        if self.conversion_type == ConversionType.FACTOR:
            return Decimal(str(qty)) * self.factor
        from .manage_inventory.utils.uom_formula import evaluate_formula, build_context
        return evaluate_formula(self.formula, build_context(qty, item))

    def apply_inverse(self, qty, item=None):
        """Convert a to_uom quantity back into a from_uom quantity (reverse)."""
        from decimal import Decimal
        from django.core.exceptions import ValidationError
        if self.conversion_type == ConversionType.FACTOR:
            if not self.factor:
                raise ValidationError("Conversion factor is zero; cannot invert.")
            return Decimal(str(qty)) / self.factor
        if not self.inverse_formula:
            raise ValidationError(
                f"No inverse formula defined for the conversion {self.from_uom} → {self.to_uom}."
            )
        from .manage_inventory.utils.uom_formula import evaluate_formula, build_context
        return evaluate_formula(self.inverse_formula, build_context(qty, item))

    def __str__(self):
        if self.conversion_type == ConversionType.FORMULA:
            return f"{self.from_uom.symbol} → {self.to_uom.symbol}: {self.formula}"
        return f"1 {self.from_uom.symbol} = {self.factor} {self.to_uom.symbol}"


class ItemCategory(models.Model):

    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    code=models.CharField(max_length=50,null=False,blank=False)
    company=models.ForeignKey(CompanyModelSnapShot,null=False,blank=False,on_delete=models.PROTECT)

    name=models.CharField(max_length=100)
    parent=models.ForeignKey('self',null=True,blank=True,on_delete=models.PROTECT,related_name='children_item_category')

    # Valuation method of Item category. Default-Weighted Average
    valuation_method = models.CharField(
        max_length=30,
        choices=ValuationMethods,
        default="WEIGHTED_AVG",
    )

    # Ledger Integration
    inventory_account=models.ForeignKey(
        Account,null=True,blank=True,on_delete=models.PROTECT,related_name='inventory_item_categories'
    )
    # Cost of Goods Sold (COGS) account
    cogs_account=models.ForeignKey(
        Account,null=True,blank=True,on_delete=models.PROTECT,related_name='cogs_item_categories'
    )

    adjustment_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT,
        related_name="inventory_adjustment_categories"
    )

    # Work-in-Progress (project consumption capitalization) asset account. When a
    # material issue is tagged to a project, consumption is capitalized here
    # (Dr WIP / Cr Inventory) and later relieved to COGS; non-project issues post
    # straight to cogs_account.
    wip_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT,
        related_name="wip_item_categories"
    )

    # Direct Cost expense account. When a project-tagged material issue consumes a
    # NON-budget (general) item, the spend is expensed straight to the project here
    # (Dr Direct Cost / Cr Inventory) with the project tagged as sub-ledger party —
    # instead of capitalizing to WIP (budgeted BOQ items) or COGS (non-project).
    direct_cost_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT,
        related_name="direct_cost_item_categories"
    )

    # Sales: revenue credited when an item of this category is invoiced, the contra-revenue
    # debited on a return / credit note, and where line discounts go when shown gross.
    # Blank falls back to SalesAccountingConfig. Finished goods are stocked at this
    # category's inventory_account, so production output reconciles like any receipt.
    sales_revenue_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT,
        related_name="sales_revenue_item_categories"
    )
    sales_return_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT,
        related_name="sales_return_item_categories"
    )
    sales_discount_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT,
        related_name="sales_discount_item_categories"
    )

    is_active = models.BooleanField(default=True)
    category_priority=models.IntegerField(null=False,blank=False,default=0)

    class Meta:
        verbose_name="Item Category"
        verbose_name_plural="Item Categories"
        ordering=['-category_priority']
        constraints = [
            models.UniqueConstraint(fields=['company', 'code'], name='uniq_item_category_code_per_company'),
        ]

    def generate_code(self):
        if self.parent:
            siblings = ItemCategory.objects.filter(
                company=self.company, parent=self.parent
            ).exclude(pk=self.pk)
            prefix = self.parent.code + "-"
            existing_nums = []
            for s in siblings:
                if s.code.startswith(prefix):
                    suffix = s.code[len(prefix):]
                    if suffix.isdigit():
                        existing_nums.append(int(suffix))
            next_num = max(existing_nums) + 1 if existing_nums else 1
        else:
            roots = ItemCategory.objects.filter(
                company=self.company, parent__isnull=True
            ).exclude(pk=self.pk)
            prefix = "IC-"
            existing_nums = []
            for r in roots:
                if r.code.startswith(prefix):
                    suffix = r.code[len(prefix):]
                    if suffix.isdigit():
                        existing_nums.append(int(suffix))
            next_num = max(existing_nums) + 1 if existing_nums else 1

        candidate = f"{prefix}{next_num:03d}"
        # Ensure uniqueness within the company
        while ItemCategory.objects.filter(company=self.company, code=candidate).exclude(pk=self.pk).exists():
            next_num += 1
            candidate = f"{prefix}{next_num:03d}"
        return candidate

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = self.generate_code()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Item Category ({self.company.company_name}): {self.name} | Code: {self.code}"

class ItemSubCategory(models.Model):
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    code = models.CharField(max_length=50,null=False,blank=False)
    category=models.ForeignKey(ItemCategory,null=False,blank=False,on_delete=models.PROTECT,related_name='subcategories')
    name=models.CharField(max_length=100)

    class Meta:
        verbose_name="Item Sub-Category"
        verbose_name_plural="Item Sub-Categories"
        constraints = [
            models.UniqueConstraint(fields=['category', 'name'], name='uniq_subcategory_name_per_category'),
        ]

    def __str__(self):
        return f"Item Sub Category: {self.name} | Category: {self.category.name} | Code: {self.code}"
    
    def generate_code(self):
        category_code = self.category.code
        prefix = f"{category_code}-IS-"
        existing_numbers = []
        siblings = ItemSubCategory.objects.filter(
            category=self.category
        ).exclude(pk=self.pk)
        for subcategory in siblings:
            if subcategory.code.startswith(prefix):
                suffix = subcategory.code[len(prefix):]
                if suffix.isdigit():
                    existing_numbers.append(int(suffix))
        next_num = max(existing_numbers) + 1 if existing_numbers else 1
        return f"{prefix}{next_num:03d}"

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = self.generate_code()
        super().save(*args, **kwargs)



class Item(models.Model):

    id=models.UUIDField(primary_key=True,null=False,blank=False,default=uuid.uuid4)
    sku=models.CharField(null=False,blank=False,max_length=100)
    company=models.ForeignKey(CompanyModelSnapShot,null=False,blank=False,on_delete=models.PROTECT)
    sub_category=models.ForeignKey(ItemSubCategory,null=False,blank=False,on_delete=models.PROTECT,related_name='items')

    name=models.CharField(null=False,blank=False,max_length=200)

    # Unit of measure
    base_uom=models.ForeignKey(UnitOfMeasure,null=False,blank=False,on_delete=models.PROTECT,related_name='base_uom')
    purchase_uom=models.ForeignKey(UnitOfMeasure,null=False,blank=False,on_delete=models.PROTECT,related_name='purchase_uom')
    sale_uom=models.ForeignKey(UnitOfMeasure,null=False,blank=False,on_delete=models.PROTECT,related_name='sale_uom')

    is_stock_item=models.BooleanField(default=False)
    is_consumable=models.BooleanField(default=False) #In KGECOM ERP is stock item=is_consumable. Merge accordingly
    is_service=models.BooleanField(default=False)
    is_producible = models.BooleanField(default=False)  # RMC/Asphalt FG items
    is_tool = models.BooleanField(default=False)        # returnable tools/equipment

    min_stock_level = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)
    reorder_qty = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)

    is_batch_tracked = models.BooleanField(default=False)
    is_serial_tracked = models.BooleanField(default=False)

    # ── Rich catalogue attributes (enriched master) ──────────────────────────
    barcode = models.CharField(max_length=100, null=True, blank=True, help_text='Barcode / UPC / EAN')
    description = models.TextField(null=True, blank=True)
    specification = models.TextField(null=True, blank=True)
    brand = models.CharField(max_length=150, null=True, blank=True)
    manufacturer = models.CharField(max_length=200, null=True, blank=True)

    weight = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True)
    weight_uom = models.ForeignKey(
        UnitOfMeasure, null=True, blank=True, on_delete=models.PROTECT,
        related_name='weight_uom_items',
    )
    length = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True)
    width = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True)
    height = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True)

    hs_code = models.CharField(max_length=30, null=True, blank=True, help_text='Harmonised System / customs tariff code')
    default_tax_code = models.ForeignKey(
        'tax_management.TaxCode', null=True, blank=True, on_delete=models.PROTECT,
        related_name='default_tax_items',
    )
    image_url = models.URLField(max_length=500, null=True, blank=True)

    default_warehouse = models.ForeignKey(
        'warehouse_management.Warehouse', null=True, blank=True, on_delete=models.PROTECT,
        related_name='default_items',
    )
    # Per-item valuation override; falls back to the category's valuation_method when null.
    valuation_method_override = models.CharField(
        max_length=30, choices=ValuationMethods, null=True, blank=True,
    )

    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name="Item"
        verbose_name_plural="Items"
        constraints = [
            models.UniqueConstraint(fields=['company', 'sku'], name='uniq_item_sku_per_company'),
        ]

    def __str__(self):
        return f"Item ({self.company.company_name}): {self.name} | Category: {self.sub_category.category.name} | Sub-Category: {self.sub_category.name} | SKU: {self.sku}"

    def generate_sku(self):
        prefix = self.sub_category.code
        existing_numbers = []
        items = Item.objects.filter(
            sub_category=self.sub_category
        ).exclude(pk=self.pk)
        for item in items:
            if item.sku.startswith(f"{prefix}-"):
                suffix = item.sku[len(prefix) + 1:]
                if suffix.isdigit():
                    existing_numbers.append(int(suffix))
        next_num = max(existing_numbers) + 1 if existing_numbers else 1
        sku = f"{prefix}-{next_num:03d}"

        while Item.objects.filter(sku=sku).exists():
            next_num += 1
            sku = f"{prefix}-{next_num:03d}"
        return sku

    def save(self, *args, **kwargs):
        if not self.sku:
            self.sku = self.generate_sku()
        super().save(*args, **kwargs)

class ItemSupplier(models.Model):
    """
    Link between an Item and a Supplier that provides it. Carries the
    supplier's own SKU, the most recent purchase price and lead time, and a
    `is_preferred` flag (at most one preferred supplier per item) used by the
    reorder / auto-PO suggestion logic.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    item = models.ForeignKey(
        Item, null=False, blank=False, on_delete=models.CASCADE,
        related_name='suppliers',
    )
    supplier = models.ForeignKey(
        Supplier, null=False, blank=False, on_delete=models.PROTECT,
        related_name='supplied_items',
    )

    supplier_sku = models.CharField(max_length=100, null=True, blank=True)
    last_purchase_price = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True)
    lead_time_days = models.PositiveIntegerField(null=True, blank=True)
    is_preferred = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Item Supplier'
        verbose_name_plural = 'Item Suppliers'
        constraints = [
            models.UniqueConstraint(fields=['item', 'supplier'], name='uniq_item_supplier'),
        ]

    def __str__(self):
        flag = ' (preferred)' if self.is_preferred else ''
        return f"{self.item.sku} ← {self.supplier.supplier_name}{flag}"


class Batch(models.Model):
    """
    Batch / lot master for batch-tracked items. This is a register only —
    resolving batches on stock movements (GRN/issue) is a later phase.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False, on_delete=models.PROTECT,
        related_name='batches',
    )
    item = models.ForeignKey(
        Item, null=False, blank=False, on_delete=models.PROTECT,
        related_name='batches',
    )
    batch_number = models.CharField(max_length=100, null=False, blank=False)
    manufacture_date = models.DateField(null=True, blank=True)
    expiry_date = models.DateField(null=True, blank=True)

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Batch'
        verbose_name_plural = 'Batches'
        constraints = [
            models.UniqueConstraint(fields=['item', 'batch_number'], name='uniq_batch_number_per_item'),
        ]

    def __str__(self):
        return f"Batch {self.batch_number} | {self.item.sku}"


class SerialNumber(models.Model):
    """
    Serial number master for serial-tracked items. Register only —
    resolving serials on stock movements is a later phase.
    """

    class SerialStatus(models.TextChoices):
        IN_STOCK = 'IN_STOCK', 'In Stock'
        ISSUED = 'ISSUED', 'Issued'
        SCRAPPED = 'SCRAPPED', 'Scrapped'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False, on_delete=models.PROTECT,
        related_name='serial_numbers',
    )
    item = models.ForeignKey(
        Item, null=False, blank=False, on_delete=models.PROTECT,
        related_name='serial_numbers',
    )
    serial_no = models.CharField(max_length=100, null=False, blank=False)
    status = models.CharField(
        max_length=20, choices=SerialStatus.choices, default=SerialStatus.IN_STOCK,
    )

    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Serial Number'
        verbose_name_plural = 'Serial Numbers'
        constraints = [
            models.UniqueConstraint(fields=['item', 'serial_no'], name='uniq_serial_no_per_item'),
        ]

    def __str__(self):
        return f"Serial {self.serial_no} | {self.item.sku}"
