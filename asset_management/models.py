from django.db import models,transaction
from django.core.validators import MinValueValidator
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey
from django.core.exceptions import ValidationError

from snapshot.models import CompanyModelSnapShot, LocationModelSnapshot, EmployeeModelSnapshot
from project_management.models import Project       
from cost_center.models import CostCenter
from accounting.models import Account, JournalEntry
from supplier_management.models import Supplier
from system_manager.utils.model_utils import ModelSettings
from django.utils import timezone
from decimal import Decimal

class AssetCategoryType(models.TextChoices):
    HEAVY_EQUIPMENT       = "HEAVY_EQUIPMENT",       "Heavy Equipment"
    VEHICLE               = "VEHICLE",               "Vehicle"
    IT_EQUIPMENT          = "IT_EQUIPMENT",          "IT Equipment"
    LAND_AND_BUILDING     = "LAND_AND_BUILDING",     "Land & Building"
    PLANT_AND_MACHINERY   = "PLANT_AND_MACHINERY",   "Plant & Machinery"
    FURNITURE_AND_FIXTURE = "FURNITURE_AND_FIXTURE", "Furniture & Fixture"
    OFFICE_EQUIPMENT      = "OFFICE_EQUIPMENT",      "Office Equipment"
    INTANGIBLE            = "INTANGIBLE",            "Intangible Asset"
    OTHER                 = "OTHER",                 "Other"


class AssetStatus(models.TextChoices):
    DRAFT            = "DRAFT",            "Draft"
    ACTIVE           = "ACTIVE",           "Active"
    IDLE             = "IDLE",             "Idle"
    ASSIGNED         = "ASSIGNED",          "Assigned"
    BREAKDOWN        = "BREAKDOWN",        "Breakdown"
    UNDER_MAINTENANCE= "UNDER_MAINTENANCE","Under Maintenance"
    DISPOSED         = "DISPOSED",         "Disposed"
    SOLD             = "SOLD",             "Sold"
    LOST             = "LOST",             "Lost"


class AssetEventType(models.TextChoices):
    ACQUISITION  = "ACQUISITION",  "Acquisition"
    DEPRECIATION = "DEPRECIATION", "Depreciation"  # fixed typo
    FUEL         = "FUEL",         "Fuel"           # fixed wrong display name
    MAINTENANCE  = "MAINTENANCE",  "Maintenance"
    DISPOSAL     = "DISPOSAL",     "Disposal"


class MeterType(models.TextChoices):
    HOUR_METER = "HOUR_METER", "Hour Meter"
    ODOMETER   = "ODOMETER",   "Odometer"


class MaintenanceType(models.TextChoices):
    PREVENTIVE  = "PREVENTIVE",  "Preventive"
    CORRECTIVE  = "CORRECTIVE",  "Corrective"
    EMERGENCY   = "EMERGENCY",   "Emergency"


class WorkOrderStatus(models.TextChoices):
    OPEN        = "OPEN",        "Open"
    IN_PROGRESS = "IN_PROGRESS", "In Progress"
    COMPLETED   = "COMPLETED",   "Completed"
    CANCELLED   = "CANCELLED",   "Cancelled"


class DepreciationMethod(models.TextChoices):
    NONE               = "NONE", "No Depreciation (e.g. Land)"
    STRAIGHT_LINE      = "STRAIGHT_LINE", "Straight Line"
    REDUCING_BALANCE   = "REDUCING_BALANCE", "Reducing Balance"
    FIXED_PERCENTAGE   = "FIXED_PERCENTAGE", "Fixed Percentage on Original Cost"
    UNITS_OF_PRODUCTION = "UNITS_OF_PRODUCTION", "Units of Production"

class DepreciationConvention(models.TextChoices):
    FULL_MONTH   = "FULL_MONTH", "Full Month"
    HALF_MONTH   = "HALF_MONTH", "Half Month"
    DAILY_PRORATA = "DAILY_PRORATA", "Daily Pro-Rata"


class FuelTypes(models.TextChoices):
    GASOLINE_PETROL = "GASOLINE_PETROL", "Gasoline / Petrol"
    DIESEL          = "DIESEL",          "Diesel"
    KEROSINE        = "KEROSINE",        "Kerosene"
    LPG             = "LPG",             "Liquid Petroleum Gas (LPG)"
    CNG             = "CNG",             "Compressed Natural Gas (CNG)"
    BIODIESEL       = "BIODIESEL",       "Bio-Diesel"
    HYDROGEN        = "HYDROGEN",        "Hydrogen Fuel"
    COAL            = "COAL",            "Coal"
    WOOD            = "WOOD",            "Wood"
    ELECTRICITY     = "ELECTRICITY",     "Electricity"


class FuelUnits(models.TextChoices):
    LITER       = "LTR", "Ltr"
    GALLON      = "GAL", "Gallons"
    BARRELS     = "BBL", "Barrels (BBL)"
    CUBIC_FEET  = "CFT", "CFT"
    KG          = "KG",  "Kilograms (KG)"
    KWH         = "KWH", "KWh"

class LandAreaUnit(models.TextChoices):
    SQM     = "SQM",     "Square Meters (sqm)"
    SQFT    = "SQFT",    "Square Feet (sqft)"
    ACRE    = "ACRE",    "Acres"
    HECTARE = "HECTARE", "Hectares"
    KATHA   = "KATHA",   "Katha"
    BIGHA   = "BIGHA",   "Bigha"
    DECIMAL = "DECIMAL", "Decimal"


class FieldRequirementLevel(models.TextChoices):
    REQUIRED = "REQUIRED", "Required"
    OPTIONAL = "OPTIONAL", "Optional"
    HIDDEN   = "HIDDEN",   "Hidden"
    

class AssetField(models.TextChoices):
    # ── General identification ───────────────────────────────────────────
    BRAND               = "brand",               "Brand"
    MODEL               = "model",               "Model / Model Number"
    SERIAL_NO           = "serial_no",           "Serial Number"
    YEAR_OF_MANUFACTURE = "year_of_manufacture", "Year of Manufacture"

    # ── Vehicle & Heavy Machinery ──────────────────────────────────────────────────────────
    CHASSIS_NO          = "chassis_no",           "Chassis Number"
    ENGINE_NO           = "engine_no",           "Engine Number"
    REGISTRATION_NO     = "registration_no",     "Registration / License Plate"
    REGISTRATION_EXPIRY = "registration_expiry", "Registration Expiry Date"

    # ── Location / Land ──────────────────────────────────────────────────
    ADDRESS             = "address",             "Physical Address / Location"
    LAND_AREA           = "land_area",           "Land Area"
    LAND_AREA_UNIT      = "land_area_unit",      "Land Area Unit"
    GPS_COORDINATES     = "gps_coordinates",     "GPS Coordinates"

    # ── IT Equipment ─────────────────────────────────────────────────────
    IP_ADDRESS          = "ip_address",          "IP Address"
    MAC_ADDRESS         = "mac_address",         "MAC Address"
    HOSTNAME            = "hostname",            "Hostname"
    OS_VERSION          = "os_version",          "Operating System / Firmware"

    # ── Production Plant ────────────────────────────────────────────────
    CAPACITY            = "capacity",            "Capacity / Power Rating"
    CAPACITY_UNIT       = "capacity_unit",       "Capacity Unit"

    # ── Financial ────────────────────────────────────────────────────────
    PURCHASE_DATE       = "purchase_date",       "Purchase Date"
    PURCHASE_COST       = "purchase_cost",       "Purchase Cost"
    WARRANTY_END_DATE   = "warranty_end_date",   "Warranty End Date"

    # ── Insurance ────────────────────────────────────────────────────────
    INSURANCE_POLICY_NO = "insurance_policy_no", "Insurance Policy Number"
    INSURANCE_EXPIRY    = "insurance_expiry",    "Insurance Expiry Date"
    INSURED_VALUE       = "insured_value",       "Insured / Sum Assured Value"

    # ── Logs ────────────────────────────────────────────────────────
    REQUIRES_FUEL_LOG   = "requires_fuel_log",   "Requires Fuel Log"
    REQUIRES_METER_LOG  = "requires_meter_log",  "Requires Meter Log"
    REQUIRES_WORK_LOG   = "requires_work_log",   "Requires Work Log"


class AssetRequestStatus(models.TextChoices):
    DRAFT                 = 'DRAFT',                 'Draft'
    SUBMITTED             = 'SUBMITTED',             'Submitted'
    APPROVED              = 'APPROVED',              'Approved'
    REJECTED              = 'REJECTED',              'Rejected'

class AssetAssignmentStatus(models.TextChoices):
    WAITING_FOR_STOCK = 'WAITING_FOR_STOCK', 'Waiting for Stock'
    ASSIGNED          = 'ASSIGNED',          'Assigned'
    REMOVED           = 'REMOVED',           'Removed'

class ReturnRequestStatus(models.TextChoices):
    PENDING          = 'PENDING',          'Pending'
    APPROVED         = 'APPROVED',         'Approved'
    REJECTED         = 'REJECTED',         'Rejected'

class AssetMaintenancePlanStatus(models.TextChoices):
    ON_TRACK = "ON_TRACK", "On Track"
    DUE = "DUE", "Due"
    OVERDUE = "OVERDUE", "Overdue"
    INACTIVE = "INACTIVE", "Inactive"
    

class AssetCategory(models.Model):
    """
    Top-level grouping: Heavy Equipment, Vehicles, IT Equipment, Land, Plant, etc.
    Holds company-wide default depreciation settings.
    Sub-categories and individual assets can override these.
    """
    company     = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT, related_name="asset_categories"
    )
    name        = models.CharField(max_length=100)
    code_prefix = models.CharField(
        max_length=10,
        help_text="Short uppercase prefix, e.g. HEA, VEH, LND, PLT, ITC"
    )
    description   = models.TextField(blank=True)
    category_type = models.CharField(
        max_length=30, choices=AssetCategoryType.choices,
        blank=True, default=""
    )

    # ---------------------------------------------------------
    # Default Depreciation Policy
    # These are ONLY defaults for newly created assets/books.
    # They are NOT accounting balances.
    # ---------------------------------------------------------
    default_is_depreciable = models.BooleanField(default=True,help_text=("Whether assets under this category are depreciable. ""Land categories are typically False."))
    
    default_depreciation_method = models.CharField(max_length=40,choices=DepreciationMethod.choices,default=DepreciationMethod.STRAIGHT_LINE,
                                                   help_text=("Default depreciation method applied to assets ""created under this category."))

    default_useful_life_months = models.PositiveIntegerField(default=60,validators=[MinValueValidator(1)],
        help_text=(
            "Default estimated useful life in months."
        )
    )
    default_residual_percent = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES,default=0,validators=[MinValueValidator(0),],
        help_text=(
            "Estimated residual/salvage value as percentage "
            "of acquisition cost. Example: 10.00 means 10%."
        )
    )

    default_depreciation_rate = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES,null=True,blank=True,validators=[MinValueValidator(0),],
        help_text=(
            "Annual depreciation rate percentage. "
            "Required for reducing balance and fixed percentage methods."
        )
    )

    default_convention = models.CharField(
        max_length=30,
        choices=DepreciationConvention.choices,
        default=DepreciationConvention.FULL_MONTH,
        help_text=(
            "Controls how partial-period depreciation "
            "is calculated during acquisition/disposal periods."
        )
    )

    created_at = models.DateTimeField(null=True, blank=True, auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True,null=True,blank=True)

    class Meta:
        unique_together     = ("company", "name")
        verbose_name        = "Asset Category"
        verbose_name_plural = "Asset Categories"
    
    def save(self, *args, **kwargs):
        # Only on creation code changes
        if not self.code_prefix:                        
            base_prefix = (self.name[:3] or "").upper()
            existing = AssetCategory.objects.filter(
                company=self.company,
                code_prefix__startswith=base_prefix
            ).values_list('code_prefix', flat=True)

            if base_prefix not in existing:
                self.code_prefix = base_prefix
            else:
                numbers = []
                for code in existing:
                    if "-" in code:
                        try:
                            numbers.append(int(code.split("-")[-1]))
                        except ValueError:
                            continue
                next_number = (max(numbers) + 1) if numbers else 1
                self.code_prefix = f"{base_prefix}-{next_number:04d}"

        super().save(*args, **kwargs)
    
    def clean(self):
        """Validate depreciation config consistency."""
        rate_methods = {
            DepreciationMethod.REDUCING_BALANCE,
            DepreciationMethod.FIXED_PERCENTAGE,
        }
        if self.default_depreciation_method in rate_methods and not self.default_depreciation_rate:
            raise ValidationError({
                "default_depreciation_rate": (
                    f"Annual rate is required for {self.default_depreciation_method}."
                )
            })

    def __str__(self):
        return f"[{self.code_prefix}] {self.name}"
    

class AssetSubCategory(models.Model):
    """
    Second-level grouping within a category — for finer classification and code generation.
    Sub-category is OPTIONAL on an asset. It does NOT override depreciation settings;
    those are controlled at category level and overridden per asset only.

    Asset code format when sub-category is present:
        {category.code_prefix}-{sub_category.code_prefix}-NNNN
        e.g.  HEA-EXC-0001,  ITC-SRV-0001,  VEH-TRK-0001

    Asset code format when sub-category is absent:
        {category.code_prefix}-NNNN
        e.g.  HEA-0001,  LND-0001

    Sequence counters are completely independent:
        - Per sub-category when sub_category is set
        - Per category when sub_category is None
    """
    category    = models.ForeignKey(
        AssetCategory, on_delete=models.PROTECT,
        null=False, blank=False, related_name="sub_categories"
    )
    name        = models.CharField(max_length=100)
    code_prefix = models.CharField(
        max_length=10,
        help_text="Short uppercase prefix, e.g. EXC, BLD, LAP, SRV, TRK"
    )
    description = models.TextField(blank=True)

    created_at = models.DateTimeField(null=True, blank=True, auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True,null=True,blank=True)

    class Meta:
        unique_together     = ("category", "name","code_prefix")
        verbose_name        = "Asset Sub-Category"
        verbose_name_plural = "Asset Sub-Categories"
    
    def save(self, *args, **kwargs):
        if not self.code_prefix:                        # ← only on creation
            base = self.name[:3].upper()
            existing = AssetSubCategory.objects.filter(
                category=self.category,
                code_prefix__startswith=base
            ).values_list('code_prefix', flat=True)
            if base not in existing:
                self.code_prefix = base
            else:
                numbers = [
                    int(c.split("-")[-1])
                    for c in existing
                    if "-" in c and c.split("-")[-1].isdigit()
                ]
                n = (max(numbers) + 1) if numbers else 1
                self.code_prefix = f"{base}-{n:04d}"
        super().save(*args, **kwargs)
    
    def __str__(self):
        return f"[{self.category.code_prefix}-{self.code_prefix}] {self.name}"


class AssetFieldRequirement(models.Model):
    """
    Controls which fields are REQUIRED / OPTIONAL / HIDDEN for a given
    category or sub-category.

    Resolution priority (highest wins):
      1. Sub-category config for this field   ← checked first
      2. Category config for this field
      3. Implicit default: OPTIONAL

    This lets you express:
      Land category        → LAND_AREA=REQUIRED, SERIAL_NO=HIDDEN
      Vehicle sub-category → REGISTRATION_NO=REQUIRED, CHASSIS_NO=REQUIRED
      IT Equipment         → IP_ADDRESS=OPTIONAL, MAC_ADDRESS=REQUIRED, LAND_AREA=HIDDEN

    Only ONE of category / sub_category may be set per row.
    """
    category     = models.ForeignKey(
        AssetCategory, on_delete=models.CASCADE,
        null=True, blank=True, related_name="field_requirements"
    )
    sub_category = models.ForeignKey(
        AssetSubCategory, on_delete=models.CASCADE,
        null=True, blank=True, related_name="field_requirements"
    )
    field_name   = models.CharField(max_length=60, choices=AssetField.choices)
    requirement  = models.CharField(
        max_length=20, choices=FieldRequirementLevel.choices,
        default=FieldRequirementLevel.OPTIONAL
    )

    created_at = models.DateTimeField(null=True, blank=True, auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True,null=True,blank=True)

    class Meta:
        verbose_name        = "Asset Field Requirement"
        verbose_name_plural = "Asset Field Requirements"
        constraints = [
            models.UniqueConstraint(
                fields=["category", "field_name"],
                condition=models.Q(sub_category__isnull=True),
                name="unique_field_req_per_category"
            ),
            models.UniqueConstraint(
                fields=["sub_category", "field_name"],
                condition=models.Q(sub_category__isnull=False),
                name="unique_field_req_per_sub_category"
            ),
        ]

    def clean(self):
        if not self.category and not self.sub_category:
            raise ValidationError("Either category or sub_category must be set.")
        
        if self.sub_category and self.sub_category.category_id != getattr(self.category, "id", None):
            raise ValidationError("Passed sub-category must be of the same category passed.")

    def __str__(self):
        scope = str(self.sub_category or self.category)
        return f"{scope} | {self.field_name} → {self.requirement}"

    # ------------------------------------------------------------------
    @classmethod
    def resolve(cls, category, sub_category, field_name: str) -> str:
        
        # 1. Sub-category config (additional fields on top of category)
        if sub_category:
            req = cls.objects.filter(
                sub_category=sub_category,
                field_name=field_name
            ).first()
            if req:
                return req.requirement
            
        # 2. Category config (inherited by all sub-categories) fallback
        if category:
            req = cls.objects.filter(
                category=category,
                sub_category__isnull=True,
                field_name=field_name
            ).first()
            if req:
                return req.requirement

        # 3. Not configured at either level → hide it
        return FieldRequirementLevel.HIDDEN

    @classmethod
    def get_schema_for(cls, category, sub_category=None) -> dict:
        schema = {field.value: FieldRequirementLevel.HIDDEN for field in AssetField}

        if not category:
            return schema
        cat_reqs = cls.objects.filter(
            category=category,
            sub_category__isnull=True
        ).values_list("field_name", "requirement")

        cat_fields = set()
        for field_name, requirement in cat_reqs:
            schema[field_name] = requirement
            cat_fields.add(field_name)

        if sub_category:
            sub_reqs = (
                cls.objects.filter(sub_category=sub_category)
                .exclude(field_name__in=cat_fields)
                .values_list("field_name", "requirement")
            )
            for field_name, requirement in sub_reqs:
                schema[field_name] = requirement

        return schema

class Asset(models.Model):
    """
    Core asset record. Handles all asset types via a single wide table.

    Asset type → relevant field groups:
      Land & Buildings     → address, land_area, land_area_unit, gps_coordinates
                             depreciation_method = NONE
      Vehicles             → registration_no, registration_expiry, chassis_no,
                             engine_no, brand, model, year_of_manufacture (odometer meter)
      Heavy Machinery      → serial_no, engine_no, capacity, capacity_unit,
                             year_of_manufacture (hour meter)
      Production Plant     → serial_no, capacity, capacity_unit, year_of_manufacture
      IT Equipment         → serial_no, ip_address, mac_address, hostname, os_version
      General Equipment    → serial_no, brand, model

    All asset-type-specific fields are nullable at the DB level.
    Which are mandatory is controlled per sub-category by AssetFieldRequirement —
    enforced in the service layer via validate_field_requirements().

    Asset code format:  CAT_PREFIX-SUBCAT_PREFIX-NNNN
    e.g. HEA-EXC-0001, ITC-SRV-0001, LND-PLT-0001
    Sequence is independent per sub-category.
    """

    # ── Core identity ────────────────────────────────────────────────────
    company      = models.ForeignKey(
        CompanyModelSnapShot, on_delete=models.PROTECT, related_name="assets"
    )
    asset_code   = models.CharField(max_length=50, unique=True, blank=True)  # auto-generated
    name         = models.CharField(max_length=150)
    category     = models.ForeignKey(
        AssetCategory, on_delete=models.PROTECT, related_name="assets"
    )
    sub_category = models.ForeignKey(
        AssetSubCategory, on_delete=models.PROTECT,
        null=True, blank=True, related_name="assets"
    )
    status = models.CharField(
        max_length=30, choices=AssetStatus.choices, default=AssetStatus.ACTIVE
    )

    # ── General identification ───────────────────────────────────────────
    brand               = models.CharField(max_length=100, blank=True)
    model               = models.CharField(max_length=100, blank=True)
    serial_no           = models.CharField(max_length=120, blank=True)
    chassis_no          = models.CharField(max_length=120, blank=True)
    engine_no           = models.CharField(max_length=120, blank=True)
    year_of_manufacture = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text="4-digit year the asset was manufactured, e.g. 2019"
    )

    # ── Vehicle-specific ─────────────────────────────────────────────────
    registration_no     = models.CharField(
        max_length=80, blank=True,
        help_text="License plate or registration number"
    )
    registration_expiry = models.DateField(
        null=True, blank=True,
        help_text="Date the vehicle registration / fitness certificate expires"
    )

    # ── Location / Land / Building ───────────────────────────────────────
    address         = models.TextField(blank=True)
    land_area       = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True,
        help_text="Area of land or built-up floor area"
    )
    land_area_unit  = models.CharField(
        max_length=20, choices=LandAreaUnit.choices, null=True, blank=True
    )
    gps_coordinates = models.CharField(
        max_length=100, blank=True,
        help_text="Latitude,Longitude — e.g. 23.8103,90.4125"
    )

    # ── IT Equipment ─────────────────────────────────────────────────────
    ip_address  = models.GenericIPAddressField(
        null=True, blank=True,
        help_text="IPv4 or IPv6 address — for servers, network devices, etc."
    )
    mac_address = models.CharField(
        max_length=17, blank=True,
        help_text="Format: AA:BB:CC:DD:EE:FF"
    )
    hostname    = models.CharField(max_length=255, blank=True)
    os_version  = models.CharField(
        max_length=150, blank=True,
        help_text="e.g. Windows Server 2022, Ubuntu 22.04, Firmware v3.1"
    )

    # ── Machinery / Plant / Generator ────────────────────────────────────
    capacity      = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True,
        help_text="Rated output capacity, e.g. 500 KW, 20 Tons, 3000 m³/hr"
    )
    capacity_unit = models.CharField(
        max_length=50, blank=True,
        help_text="Unit for capacity, e.g. KW, HP, Tons, m³/hr, KVA, RPM"
    )

    # ── Financial ────────────────────────────────────────────────────────
    purchase_date     = models.DateField(null=True, blank=True)
    purchase_cost     = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0,
        validators=[MinValueValidator(0)]
    )
    warranty_end_date = models.DateField(null=True, blank=True)

    # ── Insurance ────────────────────────────────────────────────────────
    insurance_policy_no = models.CharField(max_length=120, blank=True)
    insurance_expiry    = models.DateField(null=True, blank=True)
    insured_value       = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True,
        help_text="Sum insured / assured value on the policy"
    )

    # ── Log ───────────────────────────────────────────────────────
    requires_fuel_log = models.BooleanField(default=False)
    requires_meter_log = models.BooleanField(default=False)
    requires_work_log = models.BooleanField(default=False)

    # ── Assignment ───────────────────────────────────────────────────────
    current_location = models.ForeignKey(
        LocationModelSnapshot, on_delete=models.PROTECT, null=True, blank=True
    )
    project   = models.ForeignKey(
        Project, on_delete=models.PROTECT, null=True, blank=True
    )
    custodian = models.ForeignKey(
        EmployeeModelSnapshot, on_delete=models.PROTECT, null=True, blank=True
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name        = "Asset"
        verbose_name_plural = "Assets"
        indexes = [
            models.Index(fields=["company", "status"]),
            models.Index(fields=["company", "category"]),
            models.Index(fields=["company", "sub_category"]),
            models.Index(fields=["registration_no"]),
            models.Index(fields=["serial_no"]),
        ]

    def __str__(self):
        return f"{self.asset_code} — {self.name}"

    # ------------------------------------------------------------------
    # Asset code auto-generation
    #
    # With sub-category:     CAT-SUB-NNNN   e.g.  HEA-EXC-0001
    # Without sub-category:  CAT-NNNN       e.g.  HEA-0001
    #
    # Sequence is scoped independently:
    #   - Assets under sub-category Excavator: HEA-EXC-0001, HEA-EXC-0002 ...
    #   - Assets under Heavy Equipment with no sub-category: HEA-0001, HEA-0002 ...
    #   - Two different sub-categories never share a counter.
    #
    # Thread-safe: select_for_update prevents duplicates on concurrent creates.
    # ------------------------------------------------------------------
    def save(self, *args, **kwargs):
        if not self.asset_code:
            self.asset_code = Asset.generate_code(self.category, self.sub_category)
        super().save(*args, **kwargs)

    @classmethod
    def generate_code(cls, category: AssetCategory, sub_category=None) -> str:
        """
        Returns the next unique asset code.

        Args:
            category:     AssetCategory — always required.
            sub_category: AssetSubCategory or None.

        Returns:
            "HEA-EXC-0001" when sub_category is provided.
            "HEA-0001"     when sub_category is None.

        Note on sequence isolation when sub_category is None:
            We filter on the exact two-segment prefix "HEA-" which also matches
            "HEA-EXC-0001" style codes. To keep counters truly isolated the
            service layer should prefer either always using a sub_category or
            never mixing sub-category and non-sub-category assets under the same
            category. In practice, categories like Land that have no sub-categories
            will never mix.
        """
        with transaction.atomic():
            cat_part = category.code_prefix.upper()

            if sub_category:
                sub_part    = sub_category.code_prefix.upper()
                full_prefix = f"{cat_part}-{sub_part}-"
            else:
                full_prefix = f"{cat_part}-"

            last = (
                cls.objects.select_for_update()
                .filter(asset_code__startswith=full_prefix)
                .order_by("-asset_code")
                .first()
            )
            if last:
                try:
                    seq = int(last.asset_code.split("-")[-1]) + 1
                except (ValueError, IndexError):
                    seq = 1
            else:
                seq = 1

            return f"{full_prefix}{seq:04d}"

    # ------------------------------------------------------------------
    # Depreciation effective value helpers  (2-tier: asset → category)
    # Sub-category does NOT carry depreciation overrides — it is for
    # grouping and code generation only.
    # ------------------------------------------------------------------
    @property
    def effective_useful_life_months(self):
        return self.category.default_useful_life_months

    @property
    def effective_residual_percent(self):
        return self.category.default_residual_percent

    @property
    def effective_depreciation_method(self):
        return self.category.default_depreciation_method

    @property
    def effective_depreciation_rate(self):
        return self.category.default_depreciation_rate

    @property
    def effective_convention(self):
        return self.category.default_convention

    @property
    def is_depreciable(self) -> bool:
        """
        Driven by the category's default_is_depreciable flag.
        Land categories (default_is_depreciable=False) are skipped by the scheduler.
        """
        return self.category.default_is_depreciable

    @property
    def full_prefix(self) -> str:
        """
        Returns the composite code prefix used in the asset_code for display.
        e.g. "HEA-EXC" when sub_category is set, "HEA" otherwise.
        """
        if self.sub_category:
            return f"{self.category.code_prefix.upper()}-{self.sub_category.code_prefix.upper()}"
        return self.category.code_prefix.upper()

    # ------------------------------------------------------------------
    # Dynamic field requirement validation
    # Call from service layer (create_asset / update_asset) BEFORE saving.
    # ------------------------------------------------------------------
    def validate_field_requirements(self) -> dict:
        """
        Checks every configurable field against AssetFieldRequirement rules.
        Resolution: sub-category config (if sub_category set) → category config → OPTIONAL.

        Returns:
            {field_name: error_message} for every REQUIRED violation.
            Empty dict means all requirements are satisfied.

        Usage in service layer:
            errors = asset.validate_field_requirements()
            if errors:
                raise ValidationError(errors)
        """
        FIELD_TO_VALUE = {
            AssetField.BRAND:                    self.brand,
            AssetField.MODEL:                    self.model,
            AssetField.SERIAL_NO:                self.serial_no,
            AssetField.CHASSIS_NO:               self.chassis_no,
            AssetField.ENGINE_NO:                self.engine_no,
            AssetField.YEAR_OF_MANUFACTURE:      self.year_of_manufacture,
            AssetField.REGISTRATION_NO:          self.registration_no,
            AssetField.REGISTRATION_EXPIRY:      self.registration_expiry,
            AssetField.ADDRESS:                  self.address,
            AssetField.LAND_AREA:                self.land_area,
            AssetField.LAND_AREA_UNIT:           self.land_area_unit,
            AssetField.GPS_COORDINATES:          self.gps_coordinates,
            AssetField.IP_ADDRESS:               self.ip_address,
            AssetField.MAC_ADDRESS:              self.mac_address,
            AssetField.HOSTNAME:                 self.hostname,
            AssetField.OS_VERSION:               self.os_version,
            AssetField.CAPACITY:                 self.capacity,
            AssetField.CAPACITY_UNIT:            self.capacity_unit,
            AssetField.PURCHASE_DATE:            self.purchase_date,
            AssetField.PURCHASE_COST:            self.purchase_cost,
            AssetField.WARRANTY_END_DATE:        self.warranty_end_date,
            AssetField.INSURANCE_POLICY_NO:      self.insurance_policy_no,
            AssetField.INSURANCE_EXPIRY:         self.insurance_expiry,
            AssetField.INSURED_VALUE:            self.insured_value,
            AssetField.REQUIRES_FUEL_LOG:        self.requires_fuel_log,
            AssetField.REQUIRES_METER_LOG:       self.requires_meter_log,
            AssetField.REQUIRES_WORK_LOG:        self.requires_work_log
        }

        errors = {}
        # Build a human-readable scope label for error messages
        scope_label = (
            f"{self.sub_category.name} ({self.category.name})"
            if self.sub_category
            else self.category.name
        )

        for field_enum, value in FIELD_TO_VALUE.items():
            level = AssetFieldRequirement.resolve(
                category=self.category,
                sub_category=self.sub_category,   # safe — resolve() handles None
                field_name=field_enum.value,
            )
            is_empty = (
                value is None
                or value == ""
                or (field_enum == AssetField.PURCHASE_COST and value == 0)
            )
            if level == FieldRequirementLevel.REQUIRED and is_empty:
                label = AssetField(field_enum.value).label
                errors[field_enum.value] = (
                    f"{label} is required for {scope_label} assets."
                )

        return errors
    
class AssetStatusHistory(models.Model):

    asset = models.ForeignKey(Asset,on_delete=models.PROTECT,related_name='asset_status_history')
    current_status = models.CharField(max_length=30, choices=AssetStatus.choices)

    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        verbose_name        = "Asset Status History"
        verbose_name_plural = "Asset Status Histories"
        indexes             = [models.Index(fields=["asset"])]

    def __str__(self):
        return f"Asset: {self.asset.name}. Asset current status changed {self.current_status.capitalize()}"


class AssetCustodianHistory(models.Model):

    asset = models.ForeignKey(Asset,on_delete=models.PROTECT,related_name='asset_custodian_history')
    custodian = models.ForeignKey(EmployeeModelSnapshot, on_delete=models.PROTECT, null=True, blank=True)
    assigned_from = models.DateField(auto_now_add=True)
    assigned_to   = models.DateField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Asset Custodian History"
        verbose_name_plural = "Asset Custodian Histories"
        indexes             = [models.Index(fields=["asset", "assigned_from"])]

    def __str__(self):
        assigned_till = self.assigned_to if self.assigned_to else "-"
        return f"Asset: {self.asset.name}, Current Custodian: {self.custodian.employee_full_name} ({self.custodian.employee_id}). Assigned From: {self.assigned_from}. Assigned Till: {assigned_till}"

class AssetRequest(models.Model):

    REQUEST_PERSONAL = 'PERSONAL'
    REQUEST_PROJECT  = 'PROJECT'
    REQUEST_TYPE_CHOICES = [('PERSONAL', 'Personal'), ('PROJECT', 'Project')]

    DURATION_TEMPORARY = 'TEMPORARY'
    DURATION_PERMANENT = 'PERMANENT'
    DURATION_CHOICES = [('TEMPORARY', 'Temporary'), ('PERMANENT', 'Permanent')]

    company       = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT)
    request_type  = models.CharField(max_length=20, choices=REQUEST_TYPE_CHOICES)
    requester     = models.ForeignKey(EmployeeModelSnapshot, on_delete=models.PROTECT, related_name='asset_requests')
    project       = models.ForeignKey(Project, on_delete=models.PROTECT, null=True, blank=True)
    sub_category  = models.ForeignKey(AssetSubCategory, on_delete=models.PROTECT)
    quantity      = models.PositiveIntegerField(default=1)
    description   = models.TextField(blank=True)
    justification = models.TextField()
    required_date = models.DateField()
    duration_type    = models.CharField(max_length=20, choices=DURATION_CHOICES, default=DURATION_PERMANENT)
    duration_months  = models.PositiveIntegerField(null=True, blank=True)  
    status        = models.CharField(max_length=30, choices=AssetRequestStatus.choices, default=AssetRequestStatus.DRAFT)
    created_at    = models.DateTimeField(auto_now_add=True)
    updated_at    = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Asset Request'

    def get_notification_id(self):
        return self.pk

    def clean(self):
        if self.request_type == self.REQUEST_PROJECT and not self.project_id:
            raise ValidationError("Project is required for project-type requests.")
        if self.duration_type == self.DURATION_TEMPORARY and not self.duration_months:
            raise ValidationError("Duration months is required for temporary requests.")
        


class AssetAssignment(models.Model):
    asset         = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="assignments",null=True, blank=True)
    assigned_from = models.DateField(auto_now_add=True)
    assigned_to   = models.DateField(null=True, blank=True)   # null = currently open

    location  = models.ForeignKey(LocationModelSnapshot, on_delete=models.PROTECT, null=True, blank=True)
    project   = models.ForeignKey(Project,               on_delete=models.PROTECT, null=True, blank=True)
    operator  = models.ForeignKey(EmployeeModelSnapshot, on_delete=models.PROTECT, null=True, blank=True)
    notes     = models.TextField(blank=True)

    request   = models.OneToOneField(AssetRequest, on_delete=models.PROTECT,null=True, blank=True, related_name='assignment')
    status    = models.CharField(max_length=30, choices=AssetAssignmentStatus.choices,null=True, blank=True)
    condition = models.TextField(blank=True)

    created_at    = models.DateTimeField(auto_now_add=True)
    updated_at    = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name        = "Asset Assignment"
        verbose_name_plural = "Asset Assignments"
        indexes             = [models.Index(fields=["asset", "assigned_from"])]

    def __str__(self):
        return f"Assignment: {self.asset.name}  from {self.assigned_from}" if self.asset else f"{self.pk}"

class AssetMeterReading(models.Model):
    asset         = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="meter_readings")
    meter_type    = models.CharField(max_length=20, choices=MeterType.choices, default=MeterType.HOUR_METER)
    reading_at    = models.DateTimeField(auto_now_add=True)
    reading_value = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, validators=[MinValueValidator(0)])
    source_note   = models.CharField(max_length=200, blank=True)

    created_at    = models.DateTimeField(auto_now_add=True)
    updated_at    = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name        = "Asset Meter Reading"
        verbose_name_plural = "Asset Meter Readings"
        indexes             = [models.Index(fields=["asset", "meter_type", "reading_at"])]

    def __str__(self):
        return f"{self.asset.asset_code} | {self.meter_type} | {self.reading_value}"
    
    def can_delete(self):
        work_log_count = self.work_logs.count()
        if work_log_count > 0:
            return False, f"Cannot delete. This meter reading has {work_log_count} associated work log(s)."
        return True, "This meter reading can be deleted."


class AssetFuelLog(models.Model):
    asset     = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="fuel_logs")
    fuel_date     = models.DateField()
    fuel_type     = models.CharField(max_length=50, choices=FuelTypes.choices, default=FuelTypes.DIESEL)
    quantity      = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, validators=[MinValueValidator(0)])
    unit          = models.CharField(max_length=20, choices=FuelUnits.choices, default=FuelUnits.LITER)
    rate_per_unit = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, validators=[MinValueValidator(0)])
    total_cost    = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, validators=[MinValueValidator(0)])

    supplier  = models.ForeignKey(Supplier, on_delete=models.PROTECT, null=True, blank=True)
    slip_no   = models.CharField(max_length=80, blank=True)
    notes     = models.TextField(blank=True)

    created_at    = models.DateTimeField(auto_now_add=True)
    updated_at    = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name        = "Asset Fuel Log"
        verbose_name_plural = "Asset Fuel Logs"
        indexes             = [models.Index(fields=["asset", "fuel_date"])]

    def __str__(self):
        return f"Fuel: {self.asset.asset_code} on {self.fuel_date} | {self.quantity} {self.unit}"
    
    def can_delete(self):
        work_log_count = self.work_logs.count()
        if work_log_count > 0:
            return False, f"Cannot delete. This fuel log has {work_log_count} associated work log(s)."
        return True, "This fuel log can be deleted."

class AssetWorkLog(models.Model):
    asset               = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="work_logs")
    asset_meter_reading = models.ForeignKey(AssetMeterReading,on_delete=models.PROTECT,related_name="work_logs",null=True)
    asset_fuel_reading  = models.ForeignKey(AssetFuelLog,on_delete=models.PROTECT,related_name="work_logs",null=True)
    work_date           = models.DateField()

    start_time          = models.TimeField(null=True, blank=True)
    end_time            = models.TimeField(null=True, blank=True)
    start_meter         = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True)
    end_meter           = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True)
    run_hours           = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0, validators=[MinValueValidator(0)]
    )

    project     = models.ForeignKey(Project,              on_delete=models.PROTECT, null=True, blank=True)
    cost_center = models.ForeignKey(CostCenter,           on_delete=models.PROTECT, null=True, blank=True)
    operator    = models.ForeignKey(EmployeeModelSnapshot, on_delete=models.PROTECT, null=True, blank=True)

    work_description = models.TextField(blank=True)
    remarks          = models.TextField(blank=True)

    created_at    = models.DateTimeField(auto_now_add=True)
    updated_at    = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name        = "Asset Work Log"
        verbose_name_plural = "Asset Work Logs"
        unique_together     = ("asset", "work_date")
        indexes             = [models.Index(fields=["asset", "work_date"])]

    def __str__(self):
        return f"WorkLog: {self.asset.asset_code} on {self.work_date} | {self.run_hours}h"


class AssetMaintenancePlan(models.Model):
    asset                   = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="maintenance_plans")
    name                    = models.CharField(max_length=150)
    interval_days           = models.PositiveIntegerField(null=True, blank=True)
    interval_hours          = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True)
    last_service_date       = models.DateField(null=True, blank=True)
    last_service_hour_meter = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, null=True, blank=True)
    active                  = models.BooleanField(default=True)
    status = models.CharField(max_length=20,choices=AssetMaintenancePlanStatus.choices,default=AssetMaintenancePlanStatus.ON_TRACK)

    created_at    = models.DateTimeField(auto_now_add=True)
    updated_at    = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name        = "Asset Maintenance Plan"
        verbose_name_plural = "Asset Maintenance Plans"

    def __str__(self):
        return f"Plan: {self.name} for {self.asset.asset_code}"

    @property
    def next_due_date(self):
        from datetime import timedelta
        if self.last_service_date and self.interval_days:
            return self.last_service_date + timedelta(days=self.interval_days)
        return None

    @property
    def next_due_hours(self):
        if self.last_service_hour_meter is not None and self.interval_hours:
            return self.last_service_hour_meter + self.interval_hours
        return None
    

    def get_status(self):

        if not self.active:
            return AssetMaintenancePlanStatus.INACTIVE

        if self.interval_days:

            if not self.next_due_date:
                return AssetMaintenancePlanStatus.ON_TRACK

            today = timezone.now().date()

            if today > self.next_due_date:
                return AssetMaintenancePlanStatus.OVERDUE

            if today == self.next_due_date:
                return AssetMaintenancePlanStatus.DUE

            return AssetMaintenancePlanStatus.ON_TRACK


        if self.interval_hours:

            latest_reading = (
                self.asset.meter_readings
                .order_by("-reading_at")
                .first()
            )

            if not latest_reading or self.next_due_hours is None:
                return AssetMaintenancePlanStatus.ON_TRACK

            current_meter = latest_reading.reading_value

            if current_meter > self.next_due_hours:
                return AssetMaintenancePlanStatus.OVERDUE

            if current_meter == self.next_due_hours:
                return AssetMaintenancePlanStatus.DUE

            return AssetMaintenancePlanStatus.ON_TRACK

        return AssetMaintenancePlanStatus.ON_TRACK
    
    def refresh_status(self, save=True):

        new_status = self.get_status()

        if self.status != new_status:
            self.status = new_status

            if save:
                self.save(update_fields=["status", "updated_at"])

        return self.status
    
    def can_delete(self):
        work_orders_count = self.work_orders.count()
        if work_orders_count > 0:
            return False, f"Cannot delete. This asset maintainanace has {work_orders_count} associated work order(s)."
        return True, "This asset maintainance can be deleted."

class AssetWorkOrder(models.Model):
    asset            = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="work_orders")
    maintenance_plan = models.ForeignKey(
        AssetMaintenancePlan, on_delete=models.SET_NULL,
        null=True, blank=True, related_name="work_orders"
    )

    wo_number        = models.CharField(max_length=50, unique=True, blank=True)
    maintenance_type = models.CharField(max_length=20, choices=MaintenanceType.choices)
    status           = models.CharField(
        max_length=20, choices=WorkOrderStatus.choices, default=WorkOrderStatus.OPEN
    )

    description     = models.TextField(blank=True)
    failure_details = models.TextField(blank=True)

    scheduled_date = models.DateField(null=True, blank=True)
    started_at     = models.DateTimeField(null=True, blank=True)
    completed_at   = models.DateTimeField(null=True, blank=True)

    downtime_hours = models.DecimalField(
        max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0, validators=[MinValueValidator(0)]
    )

    assigned_to = models.ForeignKey(
        EmployeeModelSnapshot, on_delete=models.PROTECT,
        null=True, blank=True, related_name="assigned_work_orders"
    )
    vendor_name = models.CharField(max_length=150, blank=True)

    labor_cost    = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)
    parts_cost    = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)
    external_cost = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)
    total_cost    = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)

    project     = models.ForeignKey(Project,    on_delete=models.PROTECT, null=True, blank=True)
    cost_center = models.ForeignKey(CostCenter, on_delete=models.PROTECT, null=True, blank=True)
    remarks     = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name        = "Asset Work Order"
        verbose_name_plural = "Asset Work Orders"
        indexes = [
            models.Index(fields=["asset", "status"]),
            models.Index(fields=["asset", "scheduled_date"]),
        ]

    def __str__(self):
        return f"WO#{self.wo_number} | {self.asset.asset_code} | {self.status}"

    def save(self, *args, **kwargs):
        if not self.wo_number:
            self.wo_number = self._generate_wo_number()
        self.total_cost = self.labor_cost + self.parts_cost + self.external_cost
        super().save(*args, **kwargs)

    @classmethod
    def _generate_wo_number(cls) -> str:
        from django.utils import timezone
        today  = timezone.now().date()
        prefix = f"WO-{today.strftime('%Y%m%d')}-"
        with transaction.atomic():
            last = (
                cls.objects.select_for_update()
                .filter(wo_number__startswith=prefix)
                .order_by("-wo_number")
                .first()
            )
            seq = int(last.wo_number.split("-")[-1]) + 1 if last else 1
        return f"{prefix}{seq:04d}"

class AssetWorkOrderPart(models.Model):
    work_order  = models.ForeignKey(AssetWorkOrder, on_delete=models.CASCADE, related_name="parts")
    part_name   = models.CharField(max_length=150)
    part_number = models.CharField(max_length=100, blank=True)
    quantity    = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, validators=[MinValueValidator(0)])
    unit_cost   = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, validators=[MinValueValidator(0)])
    total_cost  = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, validators=[MinValueValidator(0)])
    supplier    = models.ForeignKey(Supplier, on_delete=models.PROTECT, null=True, blank=True)
    notes       = models.TextField(blank=True)

    class Meta:
        verbose_name        = "Work Order Part"
        verbose_name_plural = "Work Order Parts"

    def save(self, *args, **kwargs):
        self.total_cost = self.quantity * self.unit_cost
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.part_name} x{self.quantity} for WO#{self.work_order.wo_number}"

class AssetAccountingProfile(models.Model):
    category                         = models.OneToOneField(
        AssetCategory, on_delete=models.CASCADE, related_name="accounting_profile"
    )
    fixed_asset_account              = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    accumulated_depreciation_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    depreciation_expense_account     = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    maintenance_expense_account      = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    fuel_expense_account             = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    gain_on_disposal_account         = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+", null=True, blank=True)
    loss_on_disposal_account         = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+", null=True, blank=True)
    is_active                        = models.BooleanField(default=True)

    class Meta:
        verbose_name        = "Asset Accounting Profile"
        verbose_name_plural = "Asset Accounting Profiles"

    def __str__(self):
        return f"Accounting Profile — {self.category.name}"

class AssetGLLink(models.Model):
    asset              = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="gl_links")
    event_type         = models.CharField(max_length=50, choices=AssetEventType.choices)
    event_content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    event_ref_id       = models.CharField(max_length=200)
    event_ref          = GenericForeignKey("event_content_type", "event_ref_id")
    event_display_name = models.CharField(max_length=200, blank=True)
    journal_entry      = models.ForeignKey(
        JournalEntry, on_delete=models.PROTECT, related_name="asset_gl_links"
    )
    posted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name        = "Asset GL Link"
        verbose_name_plural = "Asset GL Links"
        indexes             = [models.Index(fields=["asset", "event_type", "posted_at"])]

    def __str__(self):
        return f"GLLink: {self.asset.asset_code} | {self.event_type} | JE#{self.journal_entry_id}"

class AssetSubCategoryApprovalLevel(models.Model):
    sub_category = models.ForeignKey(AssetSubCategory, on_delete=models.PROTECT, related_name='approval_levels')
    level_number = models.PositiveIntegerField()
    name         = models.CharField(max_length=255, blank=True)
    signatories  = models.ManyToManyField(EmployeeModelSnapshot, related_name='subcategory_approval_levels')

    created_at    = models.DateTimeField(auto_now_add=True)
    updated_at    = models.DateTimeField(auto_now=True)
    
    class Meta:
        unique_together = ['sub_category', 'level_number']
        ordering        = ['sub_category', 'level_number']

class AssetReturnRequest(models.Model):

    assignment = models.ForeignKey(AssetAssignment, on_delete=models.PROTECT, related_name='return_requests')
    reason     = models.TextField()
    condition  = models.TextField(blank=True)
    status     = models.CharField(max_length=30, choices=ReturnRequestStatus.choices, default=ReturnRequestStatus.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Asset Return Request"

    def get_notification_id(self):
        return self.pk



