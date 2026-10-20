import re
from uuid import uuid4
from authentication.models import ERPUserModel
from snapshot.models import CompanyModelSnapShot
from django.db import models

from system_manager.utils.model_utils import ModelSettings

# Create your models here.

class Vendor(models.Model):
    """Vendor master (formerly ``Supplier``).

    Renamed in-place from ``Supplier`` — the physical table is kept
    (``db_table`` below) so no data migration is required and every existing
    FK column (``supplier_id`` on downstream tables) stays valid. The
    ``Supplier`` alias at the bottom of this module keeps all legacy
    ``from supplier_management.models import Supplier`` imports working.
    """

    id=models.UUIDField(null=False,blank=False,default=uuid4,primary_key=True)
    company=models.ForeignKey(CompanyModelSnapShot,null=False,blank=False,on_delete=models.PROTECT)

    # Optional human-friendly code (company-unique). Feeds the SubsidiaryEntity
    # `code` and lets the PO serializer's `supplier.supplier_code` return real
    # data (via the `supplier_code` property below).
    vendor_code=models.CharField(null=True,blank=True,max_length=50)

    # Vendor Contact Information
    supplier_name=models.CharField(null=False,blank=False,max_length=200)
    contact_no=models.CharField(null=True,blank=True,max_length=30)
    email=models.EmailField(null=True,blank=True)
    representative=models.CharField(null=True,blank=True,max_length=50)
    country=models.CharField(null=True,blank=True,max_length=50)
    office_address=models.TextField(null=False,blank=True,default='')
    is_a_foreign_supplier=models.BooleanField(null=False,blank=False,default=False)

    # Vendor Bank account information
    bank_name=models.CharField(null=False,blank=True,max_length=200,default='')
    branch_name=models.CharField(null=False,blank=True,max_length=200,default='')
    account_name=models.CharField(null=False,blank=True,max_length=150,default='')
    account_no=models.CharField(null=False,blank=True,max_length=100,default='')
    bank_routing_no=models.CharField(null=False,blank=True,max_length=50,default='')

    # business information
    tin_no=models.CharField(null=True,blank=True,max_length=100)
    bin_no=models.CharField(null=True,blank=True,max_length=100)

    # Configurable vendor types (a vendor may hold several, e.g. material
    # supplier AND subcontractor). Per-type dynamic values live on the through
    # model `VendorTypeAssignment.values`.
    vendor_types=models.ManyToManyField(
        'VendorType', through='VendorTypeAssignment',
        related_name='vendors', blank=True,
    )

    # Soft-delete / lifecycle flag (added with the vendor redesign).
    is_active=models.BooleanField(null=False,blank=False,default=True)

    # A "local shop" is a lightweight vendor quick-added from a purchase form
    # (e.g. the hardware shop an employee bought cash items from). Bank details
    # and address are not demanded while this is True; clearing the flag forces
    # a complete profile through the vendor serializer, which is the "upgrade
    # to full supplier" path.
    is_local_shop=models.BooleanField(null=False,blank=False,default=False)

    created_at=models.DateTimeField(null=False,blank=False,auto_now_add=True)
    updated_at=models.DateTimeField(null=True,blank=True,auto_now=True)

    class Meta:
        # Keep the original table name so the rename requires no ALTER TABLE
        # and every downstream FK / GenericForeignKey keeps resolving.
        db_table='supplier_management_supplier'
        verbose_name="Vendor Information"
        verbose_name_plural="Vendor Informations"
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'vendor_code'],
                condition=models.Q(vendor_code__isnull=False),
                name='uniq_vendor_code_per_company',
            ),
        ]

    @property
    def name(self):
        """Alias used by some downstream serializers (e.g. asset fuel log)."""
        return self.supplier_name

    @property
    def supplier_code(self):
        """Legacy alias — lets `source='supplier.supplier_code'` resolve."""
        return self.vendor_code

    def _generate_vendor_code(self):
        """Build `{company short name[:3]}-VEN-{seq}`, e.g. `TCL-VEN-001`."""
        company_part = re.sub(r'[^A-Za-z0-9]', '', self.company.company_short_name or '')[:3].upper() or 'CMP'
        prefix = f"{company_part}-VEN"

        last_seq = 0
        existing_codes = Vendor.objects.filter(
            company=self.company, vendor_code__startswith=f"{prefix}-",
        ).values_list('vendor_code', flat=True)
        for code in existing_codes:
            suffix = code.rsplit('-', 1)[-1]
            if suffix.isdigit():
                last_seq = max(last_seq, int(suffix))
        return f"{prefix}-{last_seq + 1:03d}"

    def save(self, *args, **kwargs):
        if not self.vendor_code:
            self.vendor_code = self._generate_vendor_code()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Vendor: {self.supplier_name}"


# ---------------------------------------------------------------------------
# Backward-compatibility alias.
#
# ``Supplier`` was renamed to ``Vendor`` in place. Keeping this alias means
# every existing ``from supplier_management.models import Supplier`` import
# (across procurement, accounting, inventory, asset and planning) resolves to
# the same class object with zero downstream edits. Note ``Supplier.__name__``
# is ``'Vendor'`` — the SubsidiaryEntity signal is updated accordingly.
# ---------------------------------------------------------------------------
Supplier = Vendor


# ---------------------------------------------------------------------------
# Vendor types + dynamic per-type attributes
# ---------------------------------------------------------------------------

class VendorType(models.Model):
    """A configurable category of vendor (e.g. Material Supplier,
    Subcontractor, Transporter, Service Provider). Company-scoped so each
    company manages its own set. System types (`is_system=True`) are seeded
    and cannot be deleted."""

    MATERIAL_SUPPLIER = 'MATERIAL_SUPPLIER'
    SUBCONTRACTOR = 'SUBCONTRACTOR'
    TRANSPORTER = 'TRANSPORTER'
    SERVICE_PROVIDER = 'SERVICE_PROVIDER'

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, null=False, blank=False, on_delete=models.PROTECT, related_name='vendor_types')

    code = models.CharField(max_length=50, null=False, blank=False)
    name = models.CharField(max_length=150, null=False, blank=False)
    description = models.TextField(null=True, blank=True)

    is_system = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Vendor Type'
        verbose_name_plural = 'Vendor Types'
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(fields=['company', 'code'], name='uniq_vendor_type_company_code'),
        ]

    def __str__(self):
        return f"{self.name} ({self.code})"

    def _generate_code(self):
        """Build `{company short name[:3]}-{name[:3]}-{seq}`, e.g. `TCL-MAT-001`.
        The sequence is scoped to the company + name-prefix combination so a
        collision on the 3-char name slice just continues the count."""
        company_part = re.sub(r'[^A-Za-z0-9]', '', self.company.company_short_name or '')[:3].upper() or 'CMP'
        name_part = re.sub(r'[^A-Za-z0-9]', '', self.name or '')[:3].upper() or 'VTP'
        prefix = f"{company_part}-{name_part}"

        last_seq = 0
        existing_codes = VendorType.objects.filter(
            company=self.company, code__startswith=f"{prefix}-",
        ).values_list('code', flat=True)
        for code in existing_codes:
            suffix = code.rsplit('-', 1)[-1]
            if suffix.isdigit():
                last_seq = max(last_seq, int(suffix))
        return f"{prefix}-{last_seq + 1:03d}"

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = self._generate_code()
        super().save(*args, **kwargs)


class VendorTypeAttribute(models.Model):
    """Defines one dynamic variable ("field") that vendors of a given type
    store. The actual values are kept on `VendorTypeAssignment.values`, keyed
    by `key` and validated against this schema at the serializer layer."""

    class DataType(models.TextChoices):
        TEXT = 'TEXT', 'Text'
        NUMBER = 'NUMBER', 'Number'
        BOOLEAN = 'BOOLEAN', 'Boolean'
        DATE = 'DATE', 'Date'
        SELECT = 'SELECT', 'Select (single)'
        MULTISELECT = 'MULTISELECT', 'Select (multiple)'

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    vendor_type = models.ForeignKey(VendorType, null=False, blank=False, on_delete=models.CASCADE, related_name='attributes')

    key = models.CharField(max_length=100, null=False, blank=False)
    label = models.CharField(max_length=150, null=False, blank=False)
    data_type = models.CharField(max_length=20, choices=DataType.choices, default=DataType.TEXT)
    is_required = models.BooleanField(default=False)
    options = models.JSONField(default=list, blank=True)  # choices for SELECT/MULTISELECT
    order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Vendor Type Attribute'
        verbose_name_plural = 'Vendor Type Attributes'
        ordering = ['order', 'label']
        constraints = [
            models.UniqueConstraint(fields=['vendor_type', 'key'], name='uniq_vendor_type_attribute_key'),
        ]

    def __str__(self):
        return f"{self.vendor_type.code}.{self.key}"


class VendorTypeAssignment(models.Model):
    """Through model linking a `Vendor` to a `VendorType`, carrying that type's
    dynamic attribute values in `values` (a JSON dict keyed by attribute key)."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    vendor = models.ForeignKey(Vendor, null=False, blank=False, on_delete=models.CASCADE, related_name='type_assignments')
    vendor_type = models.ForeignKey(VendorType, null=False, blank=False, on_delete=models.PROTECT, related_name='assignments')
    company = models.ForeignKey(CompanyModelSnapShot, null=False, blank=False, on_delete=models.PROTECT, related_name='vendor_type_assignments')

    values = models.JSONField(default=dict, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Vendor Type Assignment'
        verbose_name_plural = 'Vendor Type Assignments'
        constraints = [
            models.UniqueConstraint(fields=['vendor', 'vendor_type'], name='uniq_vendor_type_assignment'),
        ]

    def __str__(self):
        return f"{self.vendor.supplier_name} → {self.vendor_type.code}"


# ---------------------------------------------------------------------------
# Vendor capability tagging (what a vendor can deliver)
# ---------------------------------------------------------------------------

class VendorCapability(models.Model):
    """Tags what a vendor is capable of delivering: a specific catalogue Item,
    a whole Item Category / Sub-category, a Service (an Item with
    `is_service=True`), or a free-form custom capability. Inventory targets use
    string FK references to avoid a circular import (inventory imports Vendor)."""

    class CapabilityType(models.TextChoices):
        ITEM = 'ITEM', 'Item'
        ITEM_CATEGORY = 'ITEM_CATEGORY', 'Item Category'
        ITEM_SUBCATEGORY = 'ITEM_SUBCATEGORY', 'Item Sub-category'
        SERVICE = 'SERVICE', 'Service'
        CUSTOM = 'CUSTOM', 'Custom'

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    vendor = models.ForeignKey(Vendor, null=False, blank=False, on_delete=models.CASCADE, related_name='capabilities')
    company = models.ForeignKey(CompanyModelSnapShot, null=False, blank=False, on_delete=models.PROTECT, related_name='vendor_capabilities')

    capability_type = models.CharField(max_length=20, choices=CapabilityType.choices)

    # Targets (exactly one populated per type; SERVICE reuses `item`).
    item = models.ForeignKey('inventory_management.Item', null=True, blank=True, on_delete=models.PROTECT, related_name='vendor_capabilities')
    item_category = models.ForeignKey('inventory_management.ItemCategory', null=True, blank=True, on_delete=models.PROTECT, related_name='vendor_capabilities')
    item_sub_category = models.ForeignKey('inventory_management.ItemSubCategory', null=True, blank=True, on_delete=models.PROTECT, related_name='vendor_capabilities')
    custom_label = models.CharField(max_length=200, null=True, blank=True)

    # Sourcing metadata.
    uom = models.ForeignKey('inventory_management.UnitOfMeasure', null=True, blank=True, on_delete=models.PROTECT, related_name='vendor_capabilities')
    is_preferred = models.BooleanField(default=False)
    lead_time_days = models.PositiveIntegerField(null=True, blank=True)
    price = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True)
    notes = models.TextField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Vendor Capability'
        verbose_name_plural = 'Vendor Capabilities'
        constraints = [
            # Exactly one target populated, matching the declared type.
            models.CheckConstraint(
                name='vendor_capability_target_matches_type',
                check=(
                    (models.Q(capability_type='ITEM') & models.Q(item__isnull=False) & models.Q(item_category__isnull=True) & models.Q(item_sub_category__isnull=True) & models.Q(custom_label__isnull=True)) |
                    (models.Q(capability_type='SERVICE') & models.Q(item__isnull=False) & models.Q(item_category__isnull=True) & models.Q(item_sub_category__isnull=True) & models.Q(custom_label__isnull=True)) |
                    (models.Q(capability_type='ITEM_CATEGORY') & models.Q(item_category__isnull=False) & models.Q(item__isnull=True) & models.Q(item_sub_category__isnull=True) & models.Q(custom_label__isnull=True)) |
                    (models.Q(capability_type='ITEM_SUBCATEGORY') & models.Q(item_sub_category__isnull=False) & models.Q(item__isnull=True) & models.Q(item_category__isnull=True) & models.Q(custom_label__isnull=True)) |
                    (models.Q(capability_type='CUSTOM') & models.Q(custom_label__isnull=False) & models.Q(item__isnull=True) & models.Q(item_category__isnull=True) & models.Q(item_sub_category__isnull=True))
                ),
            ),
            # Prevent duplicate tags of the same target for a vendor.
            models.UniqueConstraint(fields=['vendor', 'item'], condition=models.Q(item__isnull=False), name='uniq_vendor_capability_item'),
            models.UniqueConstraint(fields=['vendor', 'item_category'], condition=models.Q(item_category__isnull=False), name='uniq_vendor_capability_item_category'),
            models.UniqueConstraint(fields=['vendor', 'item_sub_category'], condition=models.Q(item_sub_category__isnull=False), name='uniq_vendor_capability_item_subcategory'),
        ]

    def __str__(self):
        return f"{self.vendor.supplier_name} :: {self.capability_type}"