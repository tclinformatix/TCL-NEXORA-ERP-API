from datetime import timezone
from django.db import models
from accounting.models import Account,JournalEntry
from django.contrib.contenttypes.fields import GenericForeignKey
from snapshot.models import CompanyModelSnapShot,LocationModelSnapshot
from django.core.validators import MaxValueValidator,MinValueValidator
from cost_center.models import CostCenter
from project_management.models import Project
from snapshot.models import EmployeeModelSnapshot
from supplier_management.models import Supplier
from django.contrib.contenttypes.models import ContentType

# Create your models here.


class AssetStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    ACTIVE = "ACTIVE", "Active"
    IDLE = "IDLE", "Idle"
    BREAKDOWN = "BREAKDOWN", "Breakdown"
    UNDER_MAINTENANCE = "UNDER_MAINTENANCE", "Under Maintenance"
    DISPOSED = "DISPOSED", "Disposed"
    SOLD = "SOLD", "Sold"
    LOST = "LOST", "Lost"

class AssetEventType(models.TextChoices):
    ACQUISITION="ACQUISITION","Acquisition"
    DEPRECIATION="DEPRECIATION","Depriciation"
    FUEL="FUEL","Depriciation"
    MAINTENANCE="MAINTENANCE","Maintenance"
    DISPOSAL="DISPOSAL","Disposal"

class AssetEventContentTypes(models.TextChoices):
    pass

class MeterType(models.TextChoices):
    HOUR_METER = "HOUR_METER", "Hour Meter"
    ODOMETER = "ODOMETER", "Odometer"

class MaintenanceType(models.TextChoices):
    PREVENTIVE = "PREVENTIVE", "Preventive"
    CORRECTIVE = "CORRECTIVE", "Corrective"
    EMERGENCY = "EMERGENCY", "Emergency"

class WorkOrderStatus(models.TextChoices):
    OPEN = "OPEN", "Open"
    IN_PROGRESS = "IN_PROGRESS", "In Progress"
    COMPLETED = "COMPLETED", "Completed"
    CANCELLED = "CANCELLED", "Cancelled"

class DepreciationMethod(models.TextChoices):
    STRAIGHT_LINE = "STRAIGHT_LINE", "Straight Line"
    DIMINISHING = "DIMINISHING", "Diminishing/Reducing Balance"
    STRAIGHT_LINE_PERCENT = "STRAIGHT_LINE_PERCENT", "Straight Line (rate of cost)"

class FuelTypes(models.TextChoices):
    GASOLINE_PETROL="GASOLINE_PETROL","Gasoline/Petrol"
    DIESEL="DIESEL","Diesel"
    KEROSINE="KEROSINE","Kerosine"
    LPG="LPG","Liquid Petrolium Gas (LPG)"
    CNG="CNG","Compressed Natural Gas (CNG)"
    BIODIESEL="BIODIESEL","Bio-Diesel"
    HYDROGEN="HYDROGEN","Hydrogen Fuel"
    COAL="COAL","Coal"
    WOOD="WOOD","Wood"
    ELECTRICITY="ELECTRICITY","Electricity"

class FuelUnits(models.TextChoices):
    LITER="LTR","Ltr"
    GALLON="GAL","Gallons"
    BARRELS="BBL","Barrels(BBL)"
    CUBIC_FEET="CFT","CFT"
    KG="KG","Kilograms (KG)"
    KWH="KWH","KWh"
    

class AssetCategory(models.Model):
    
    company=models.ForeignKey(CompanyModelSnapShot,null=False,blank=False,on_delete=models.PROTECT)
    
    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)

    # Default depreciation settings (can be overridden per asset)
    default_useful_life_months = models.PositiveIntegerField(default=60)
    # Residual value (or salvage value) is the estimated amount a company expects to receive from selling or disposing of an asset 
    # at the end of its useful life, minus any disposal costs
    default_residual_value = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    
    depreciation_method = models.CharField(
        max_length=30,
        choices=DepreciationMethod.choices,
        default=DepreciationMethod.STRAIGHT_LINE
    )
    depreciation_rate_annual = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True
    )  # e.g., 10.00 means 10% per year

    def __str__(self):
        return f"Asset Category: {self.name}"

class Asset(models.Model):
    asset_code = models.CharField(max_length=50, unique=True)  # e.g., EXC-0001
    name = models.CharField(max_length=150)
    category = models.ForeignKey(AssetCategory, on_delete=models.PROTECT)

    status = models.CharField(max_length=30, choices=AssetStatus.choices, default=AssetStatus.DRAFT)

    brand = models.CharField(max_length=100, blank=True)
    model = models.CharField(max_length=100, blank=True)
    serial_no = models.CharField(max_length=120, blank=True)
    chassis_no = models.CharField(max_length=120, blank=True)

    purchase_date = models.DateField(null=True, blank=True)
    purchase_cost = models.DecimalField(max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    warranty_end_date = models.DateField(null=True, blank=True)

    # Depreciation parameters (override category default if needed)
    useful_life_months = models.PositiveIntegerField(null=True, blank=True)
    residual_value = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)

    current_location = models.ForeignKey(LocationModelSnapshot, on_delete=models.PROTECT, null=True, blank=True)
    
    depreciation_method = models.CharField(
        max_length=30,
        choices=DepreciationMethod.choices,
        null=True, blank=True
    )  # override category
    
    depreciation_rate_annual = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True
    )  # override category

    project = models.ForeignKey(Project, on_delete=models.PROTECT, null=True, blank=True)
    custodian = models.ForeignKey(EmployeeModelSnapshot, on_delete=models.PROTECT, null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Asset: {self.asset_code} - {self.name}"

    @property
    def effective_useful_life_months(self):
        return self.useful_life_months or self.category.default_useful_life_months

    @property
    def effective_residual_value(self):
        return self.residual_value if self.residual_value is not None else self.category.default_residual_value
    
    @property
    def effective_depreciation_method(self):
        return self.depreciation_method or self.category.depreciation_method

    @property
    def effective_depreciation_rate_annual(self):
        return (self.depreciation_rate_annual
                if self.depreciation_rate_annual is not None
                else self.category.depreciation_rate_annual)

class AssetAssignment(models.Model):
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="assignments")
    assigned_from = models.DateField(auto_now_add=True)
    assigned_to = models.DateField(null=True, blank=True)

    location = models.ForeignKey(LocationModelSnapshot, on_delete=models.PROTECT, null=True, blank=True)
    project = models.ForeignKey(Project, on_delete=models.PROTECT, null=True, blank=True)
    operator = models.ForeignKey(EmployeeModelSnapshot, on_delete=models.PROTECT, null=True, blank=True)
    
    notes = models.TextField(blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["asset", "assigned_from"]),
        ]

class AssetMeterReading(models.Model):
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="meter_readings")
    meter_type = models.CharField(max_length=20, choices=MeterType.choices, default=MeterType.HOUR_METER)

    reading_at = models.DateTimeField(auto_now_add=True)
    reading_value = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(0)])
    source_note = models.CharField(max_length=200, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["asset", "meter_type", "reading_at"]),
        ]

class AssetWorkLog(models.Model):
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="work_logs")
    work_date = models.DateField()

    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)

    start_meter = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    end_meter = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)

    run_hours = models.DecimalField(max_digits=8, decimal_places=2, default=0, validators=[MinValueValidator(0)])

    project = models.ForeignKey(Project, on_delete=models.PROTECT, null=True, blank=True)
    cost_center = models.ForeignKey(CostCenter, on_delete=models.PROTECT, null=True, blank=True)
    operator = models.ForeignKey(EmployeeModelSnapshot, on_delete=models.PROTECT, null=True, blank=True)

    work_description = models.TextField(blank=True)
    remarks = models.TextField(blank=True)

    class Meta:
        unique_together = ("asset", "work_date")
        indexes = [models.Index(fields=["asset", "work_date"])]

class AssetFuelLog(models.Model):
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="fuel_logs")
    work_log = models.ForeignKey(AssetWorkLog, on_delete=models.SET_NULL, null=True, blank=True, related_name="fuel_entries")

    fuel_date = models.DateField()
    fuel_type = models.CharField(max_length=50, choices=FuelTypes.choices,default=FuelTypes.DIESEL)
    quantity = models.DecimalField(max_digits=10, decimal_places=4, validators=[MinValueValidator(0)])
    unit=models.CharField(choices=FuelUnits.choices,default=FuelUnits.LITER,max_length=20)
    rate_per_unit = models.DecimalField(max_digits=12, decimal_places=4, validators=[MinValueValidator(0)])
    total_cost = models.DecimalField(max_digits=14, decimal_places=4, validators=[MinValueValidator(0)])

    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, null=True, blank=True)
    slip_no = models.CharField(max_length=80, blank=True)
    notes = models.TextField(blank=True)

    class Meta:
        indexes = [models.Index(fields=["asset", "fuel_date"])]

class AssetMaintenancePlan(models.Model):
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="maintenance_plans")
    name = models.CharField(max_length=150)

    # Trigger can be time-based or meter-based
    interval_days = models.PositiveIntegerField(null=True, blank=True)
    interval_hours = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)

    last_service_date = models.DateField(null=True, blank=True)
    last_service_hour_meter = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)

    active = models.BooleanField(default=True)
    
    class Meta:
        verbose_name="Asset Maintenance Plan"
        verbose_name_plural="Asset Maintenance Plans"

class AssetAccountingProfile(models.Model):
    """
    Maps asset/category to chart accounts for GL postings.
    """
    category = models.OneToOneField(AssetCategory, on_delete=models.CASCADE, related_name="accounting_profile")

    fixed_asset_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    accumulated_depreciation_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    depreciation_expense_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    maintenance_expense_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    fuel_expense_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")

    gain_on_disposal_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+", null=True, blank=True)
    loss_on_disposal_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+", null=True, blank=True)

    # fallback if category profile missing
    is_active = models.BooleanField(default=True)

class AssetGLLink(models.Model):
    """
    Store linkage between asset events and accounting vouchers/journals.
    """
    asset = models.ForeignKey(Asset, on_delete=models.CASCADE, related_name="gl_links")
    event_type = models.CharField(max_length=50,choices=AssetEventType.choices)  # ACQUISITION / DEPRECIATION / FUEL / MAINTENANCE / DISPOSAL
    
    # TODO: Have to declare proper event_content_type choices like WORKORDER="workorder_workorder","WorkOrder"
    event_content_type=models.ForeignKey(ContentType,choices=AssetEventContentTypes.choices,max_length=50,on_delete=models.CASCADE)
    event_ref_id = models.CharField(max_length=200, blank=True)  # e.g., work_order_id or fuel_log_id
    event_ref=GenericForeignKey(ct_field='event_content_type',fk_field='event_ref_id')
    event_display_name=models.CharField(null=True,blank=True,max_length=200)
    
    journal_entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT)
    posted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["asset", "event_type", "posted_at"])]
