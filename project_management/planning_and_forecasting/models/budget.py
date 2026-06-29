"""
Planning & Forecasting — Phase 3 Budget Planning models.

A *project-level planning budget* that rolls up BOQ estimates and adds CAPEX/OPEX,
multi-currency, versioning + signatory approval, cost/profit-center allocation,
and (Parts 3-4) variance, cashflow and rolling forecast.

Design rule (SDD): *planned* figures live here; *actual*/*committed* figures are
referenced from finance (accounting/procurement) and never re-keyed. Finance
masters are hard-FK'd: GL accounts, currency, tax codes, cost centers all point
at their owning app so referential integrity is enforced at the database.

    Project 1─* ProjectBudget 1─* BudgetVersion 1─* BudgetLine
    BudgetVersion 1─* BudgetCostCenterAllocation
"""

import uuid
from decimal import Decimal

from django.db import models
from django.core.exceptions import ValidationError

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project


# ---- shared choices ---------------------------------------------------------
COST_NATURE_CHOICES = (
    ('capex', 'Capital Expenditure'),
    ('opex', 'Operating Expenditure'),
)

COST_TYPE_CHOICES = (
    ('labor', 'Labor'),
    ('equipment', 'Equipment'),
    ('procurement', 'Procurement / Materials'),
    ('subcontract', 'Subcontract'),
    ('operational', 'Operational'),
    ('overhead', 'Overhead'),
    ('contingency', 'Contingency'),
    ('tax', 'Tax / VAT'),
    ('other', 'Other'),
)


class ProjectBudget(models.Model):
    """The planning-budget container for a project. Versions carry the workflow."""

    BUDGET_CLASS_CHOICES = (
        ('capex', 'CAPEX'),
        ('opex', 'OPEX'),
        ('mixed', 'Mixed'),
    )
    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('active', 'Active'),
        ('archived', 'Archived'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name='budgets')
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='project_budgets')
    title = models.CharField(max_length=200)
    code = models.CharField(max_length=50, null=True, blank=True)
    base_currency = models.ForeignKey(
        'accounting.Currency', null=True, blank=True, on_delete=models.PROTECT,
        related_name='project_budgets', help_text="Reporting (base) currency for this budget"
    )
    budget_class = models.CharField(choices=BUDGET_CLASS_CHOICES, max_length=10, default='mixed')
    status = models.CharField(choices=STATUS_CHOICES, max_length=10, default='draft')
    linked_schedule = models.ForeignKey(
        'planning_and_forecasting.ProjectSchedule', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='budgets',
        help_text="Schedule used for time-phased cost loading / cashflow"
    )
    description = models.TextField(null=True, blank=True)

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_project_budgets'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Project Budget"
        verbose_name_plural = "Project Budgets"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['project', 'status']),
            models.Index(fields=['company']),
        ]

    def __str__(self):
        return f"Budget: {self.title} | {self.project.project_name} ({self.status})"


class BudgetVersion(models.Model):
    """
    The workflow + baseline unit (mirrors BOQBudgetVersion). Editable only in
    draft; submitted through the generic Signatory Engine; an approved version
    can be frozen as the immutable baseline.
    """

    VERSION_TYPE_CHOICES = (
        ('original', 'Original'),
        ('revised', 'Revised'),
        ('forecast', 'Forecast'),
        ('rolling', 'Rolling'),
    )
    STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('frozen', 'Frozen'),
        ('superseded', 'Superseded'),
        ('revised', 'Revised'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    budget = models.ForeignKey(ProjectBudget, on_delete=models.CASCADE, related_name='versions')
    version_no = models.PositiveIntegerField(default=1)
    version_type = models.CharField(choices=VERSION_TYPE_CHOICES, max_length=10, default='original')
    status = models.CharField(choices=STATUS_CHOICES, max_length=12, default='draft')

    is_baseline = models.BooleanField(default=False, help_text="The approved+frozen reference")
    is_current = models.BooleanField(default=True, help_text="The active working version")
    description = models.TextField(null=True, blank=True)

    total_planned_cost = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                             help_text="Denormalised rollup in base currency (Σ lines + contingency)")
    contingency_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                             help_text="Version-level reserve (base currency)")

    parent_version = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.SET_NULL, related_name='revisions'
    )

    frozen_at = models.DateTimeField(null=True, blank=True)
    frozen_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='frozen_budget_versions'
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='approved_budget_versions'
    )

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_budget_versions'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Budget Version"
        verbose_name_plural = "Budget Versions"
        ordering = ['budget', '-version_no']
        unique_together = [['budget', 'version_no']]
        indexes = [
            models.Index(fields=['budget', 'status']),
            models.Index(fields=['budget', 'is_current']),
            models.Index(fields=['budget', 'is_baseline']),
        ]

    def __str__(self):
        return f"Budget v{self.version_no}: {self.budget.title} ({self.status})"

    # ---- Signatory Engine contract (used from Part 2) ----
    def get_notification_id(self):
        return self.pk

    def get_approval_version(self):
        """Return the version that holds active approvals (handles reject→new-draft)."""
        from django.contrib.contenttypes.models import ContentType
        from system_manager.signatory_layer.models import ERPSignatoryApproval
        content_type = ContentType.objects.get_for_model(self)
        if ERPSignatoryApproval.objects.filter(
            task_content_type=content_type, task_object_id=str(self.pk)
        ).exists():
            return self
        for version in BudgetVersion.objects.filter(budget=self.budget).order_by('-version_no'):
            if version.pk == self.pk:
                continue
            if ERPSignatoryApproval.objects.filter(
                task_content_type=content_type, task_object_id=str(version.pk)
            ).exists():
                return version
        return self


class BudgetCategory(models.Model):
    """Company-level reference tree for cost categories (Labor, Equipment, ...)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='budget_categories')
    name = models.CharField(max_length=120)
    code = models.CharField(max_length=50)
    cost_nature = models.CharField(choices=COST_NATURE_CHOICES, max_length=10, default='opex')
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='children')
    default_gl_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.SET_NULL, related_name='budget_categories'
    )
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Budget Category"
        verbose_name_plural = "Budget Categories"
        ordering = ['company', 'code']
        unique_together = [['company', 'code']]
        indexes = [
            models.Index(fields=['company', 'is_active']),
        ]

    def __str__(self):
        return f"BudgetCategory {self.code} — {self.name} ({self.cost_nature})"


class BudgetLine(models.Model):
    """
    A single planned cost row on a version. Optionally cost-loaded against a
    schedule task / scope item, allocated to a cost or profit center, mapped to
    a GL account and tax code, and linked to its originating BOQ estimate line.
    """

    SOURCE_CHOICES = (
        ('manual', 'Manual'),
        ('boq', 'Loaded from BOQ estimate'),
        ('resource_load', 'Loaded from resource assignments'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version = models.ForeignKey(BudgetVersion, on_delete=models.CASCADE, related_name='lines')
    category = models.ForeignKey(BudgetCategory, null=True, blank=True, on_delete=models.PROTECT, related_name='lines')
    cost_nature = models.CharField(choices=COST_NATURE_CHOICES, max_length=10, default='opex')
    cost_type = models.CharField(choices=COST_TYPE_CHOICES, max_length=15, default='other')
    source = models.CharField(choices=SOURCE_CHOICES, max_length=15, default='manual',
                              help_text="How the line was created (drives idempotent re-loads)")

    # ---- cost objects ----
    schedule_task = models.ForeignKey(
        'planning_and_forecasting.ScheduleTask', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='budget_lines'
    )
    scope_item = models.ForeignKey(
        'planning_and_forecasting.ScopeItem', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='budget_lines'
    )
    cost_center = models.ForeignKey(
        'cost_center.CostCenter', null=True, blank=True, on_delete=models.PROTECT,
        related_name='budget_lines', help_text="A CostCenter with center_kind='cost'"
    )
    profit_center = models.ForeignKey(
        'cost_center.CostCenter', null=True, blank=True, on_delete=models.PROTECT,
        related_name='profit_budget_lines', help_text="A CostCenter with center_kind='profit'"
    )
    department_ref = models.CharField(max_length=64, null=True, blank=True, help_text="HRM department id (allocation)")
    gl_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT, related_name='budget_lines'
    )
    boq_budget_line = models.ForeignKey(
        'budgeting_and_estimation.BOQBudgetingLine', null=True, blank=True,
        on_delete=models.SET_NULL, related_name='planning_budget_lines'
    )

    description = models.CharField(max_length=255, null=True, blank=True)

    # ---- amounts (txn currency + base) ----
    quantity = models.DecimalField(max_digits=18, decimal_places=3, default=1)
    unit = models.ForeignKey(
        'inventory_management.UnitOfMeasure', null=True, blank=True, on_delete=models.SET_NULL, related_name='budget_lines'
    )
    unit_rate = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    currency = models.ForeignKey(
        'accounting.Currency', null=True, blank=True, on_delete=models.PROTECT, related_name='budget_lines',
        help_text="Transaction currency (defaults to the budget base currency)"
    )
    fx_rate = models.DecimalField(max_digits=18, decimal_places=6, default=1, help_text="Txn → base conversion rate")
    planned_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0, help_text="quantity × unit_rate (txn)")
    planned_amount_base = models.DecimalField(max_digits=18, decimal_places=3, default=0, help_text="planned_amount × fx_rate")

    tax_code = models.ForeignKey(
        'tax_management.TaxCode', null=True, blank=True, on_delete=models.PROTECT, related_name='budget_lines'
    )
    tax_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0, help_text="Tax (base currency)")
    vat_amount = models.DecimalField(max_digits=18, decimal_places=3, default=0, help_text="Recoverable VAT (base currency)")

    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Budget Line"
        verbose_name_plural = "Budget Lines"
        ordering = ['version', 'sort_order']
        indexes = [
            models.Index(fields=['version', 'cost_type']),
            models.Index(fields=['version', 'cost_center']),
            models.Index(fields=['schedule_task']),
        ]

    def __str__(self):
        return f"Line {self.cost_type} {self.planned_amount_base} | {self.description or ''}"


class BudgetCostCenterAllocation(models.Model):
    """
    Splits a version's planned cost across cost/profit centers and departments.
    Allocations on a version must sum to 100% (validated in the service).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version = models.ForeignKey(BudgetVersion, on_delete=models.CASCADE, related_name='allocations')
    cost_center = models.ForeignKey(
        'cost_center.CostCenter', null=True, blank=True, on_delete=models.PROTECT, related_name='budget_allocations'
    )
    profit_center = models.ForeignKey(
        'cost_center.CostCenter', null=True, blank=True, on_delete=models.PROTECT, related_name='profit_budget_allocations'
    )
    department_ref = models.CharField(max_length=64, null=True, blank=True)
    allocation_pct = models.DecimalField(max_digits=6, decimal_places=3, default=0, help_text="Percentage of the version total")
    amount_base = models.DecimalField(max_digits=18, decimal_places=3, default=0, help_text="Resolved amount (base currency)")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Budget Cost-Center Allocation"
        verbose_name_plural = "Budget Cost-Center Allocations"
        ordering = ['version', '-allocation_pct']
        indexes = [
            models.Index(fields=['version']),
        ]

    def clean(self):
        super().clean()
        if not self.cost_center_id and not self.profit_center_id and not self.department_ref:
            raise ValidationError("An allocation must target a cost center, profit center or department.")

    def __str__(self):
        target = self.cost_center_id or self.profit_center_id or self.department_ref or 'unassigned'
        return f"Allocation {self.allocation_pct}% → {target}"


class BudgetActualLink(models.Model):
    """
    Bridges a planned `BudgetLine` to an *actual* finance record (GL journal,
    vendor bill, payment, GRN, payroll). We store only a reference + the synced
    base-currency amount — the GL/AP truth is never duplicated here.
    """

    ACTUAL_SOURCE_CHOICES = (
        ('gl_journal', 'GL Journal'),
        ('vendor_bill', 'Vendor Bill'),
        ('payment', 'Payment'),
        ('grn', 'Goods Receipt Note'),
        ('material_issue', 'Material Issue'),
        ('payroll', 'Payroll'),
        ('subcontract_ra', 'Subcontractor RA Bill'),  # Phase 11 — certified RA bill actual
        ('wip_relief', 'WIP Relief'),                 # Phase 11 — WIP→COGS relief / POC recognition
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    budget_line = models.ForeignKey(BudgetLine, on_delete=models.CASCADE, related_name='actual_links')
    actual_source = models.CharField(choices=ACTUAL_SOURCE_CHOICES, max_length=15)
    actual_reference_id = models.CharField(max_length=120, help_text="PK/identifier of the source record")
    actual_amount_base = models.DecimalField(max_digits=18, decimal_places=3, default=0)
    actual_date = models.DateField(null=True, blank=True)
    description = models.CharField(max_length=255, null=True, blank=True)
    synced_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Budget Actual Link"
        verbose_name_plural = "Budget Actual Links"
        ordering = ['budget_line', '-actual_date']
        unique_together = [['budget_line', 'actual_source', 'actual_reference_id']]
        indexes = [
            models.Index(fields=['budget_line']),
        ]

    def __str__(self):
        return f"Actual[{self.actual_source}] {self.actual_amount_base} → line {self.budget_line_id}"


class BudgetVariance(models.Model):
    """
    Materialised planned-vs-committed-vs-actual fact for a version, refreshed by
    `sync-actuals`. A null `cost_type`/`cost_center` row is the version-level total.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    version = models.ForeignKey(BudgetVersion, on_delete=models.CASCADE, related_name='variances')
    cost_type = models.CharField(choices=COST_TYPE_CHOICES, max_length=15, null=True, blank=True)
    cost_center = models.ForeignKey(
        'cost_center.CostCenter', null=True, blank=True, on_delete=models.SET_NULL, related_name='budget_variances'
    )
    as_of_date = models.DateField()
    planned_base = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    committed_base = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    actual_base = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    variance_base = models.DecimalField(max_digits=20, decimal_places=3, default=0,
                                        help_text="planned − (committed + actual)")
    variance_pct = models.DecimalField(max_digits=9, decimal_places=3, default=0)
    computed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Budget Variance"
        verbose_name_plural = "Budget Variances"
        ordering = ['version', '-as_of_date', 'cost_type']
        indexes = [
            models.Index(fields=['version', 'as_of_date']),
        ]

    def __str__(self):
        scope = self.cost_type or 'TOTAL'
        return f"Variance {scope} @ {self.as_of_date} | var {self.variance_base}"


class CashflowPlan(models.Model):
    """A time-phased cash plan generated from a budget version + its schedule."""

    PERIOD_CHOICES = (
        ('week', 'Weekly'),
        ('month', 'Monthly'),
        ('quarter', 'Quarterly'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    budget = models.ForeignKey(ProjectBudget, on_delete=models.CASCADE, related_name='cashflow_plans')
    version = models.ForeignKey(BudgetVersion, null=True, blank=True, on_delete=models.SET_NULL, related_name='cashflow_plans')
    period = models.CharField(choices=PERIOD_CHOICES, max_length=10, default='month')
    start_date = models.DateField()
    end_date = models.DateField()
    currency = models.ForeignKey(
        'accounting.Currency', null=True, blank=True, on_delete=models.PROTECT, related_name='cashflow_plans'
    )
    pushed_to_forecast = models.BooleanField(default=False, help_text="Outflows pushed to accounting.cash_forecasting")

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_cashflow_plans'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Cashflow Plan"
        verbose_name_plural = "Cashflow Plans"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['budget', 'period']),
        ]

    def __str__(self):
        return f"Cashflow[{self.period}] {self.budget.title} | {self.start_date}→{self.end_date}"


class CashflowBucket(models.Model):
    """One period bucket of a cash plan: inflow/outflow, net and running cumulative."""

    SOURCE_CHOICES = (
        ('plan', 'Plan (cost loading)'),
        ('milestone', 'Payment milestone'),
        ('payment_schedule', 'Payment schedule'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    plan = models.ForeignKey(CashflowPlan, on_delete=models.CASCADE, related_name='buckets')
    bucket_date = models.DateField()
    inflow_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    outflow_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    net_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    cumulative_amount = models.DecimalField(max_digits=20, decimal_places=3, default=0)
    cost_type = models.CharField(choices=COST_TYPE_CHOICES, max_length=15, null=True, blank=True)
    source = models.CharField(choices=SOURCE_CHOICES, max_length=20, default='plan')

    class Meta:
        verbose_name = "Cashflow Bucket"
        verbose_name_plural = "Cashflow Buckets"
        ordering = ['plan', 'bucket_date']
        indexes = [
            models.Index(fields=['plan', 'bucket_date']),
        ]

    def __str__(self):
        return f"{self.bucket_date} | in {self.inflow_amount} out {self.outflow_amount} net {self.net_amount}"


class RollingForecast(models.Model):
    """Periodic re-forecast of cost-to-complete (ETC) and cost-at-completion (EAC)."""

    METHOD_CHOICES = (
        ('evm_cpi', 'EVM (BAC / CPI)'),
        ('manual', 'Manual'),
        ('trend', 'Trend'),
        # WIP revised-estimate methods (Phase 11, G1)
        ('percent_complete', 'WIP: Percentage-complete'),
        ('units_complete', 'WIP: Units-complete'),
        ('cost_to_finish', 'WIP: Cost-to-finish'),
    )

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    budget = models.ForeignKey(ProjectBudget, on_delete=models.CASCADE, related_name='rolling_forecasts')
    version = models.ForeignKey(BudgetVersion, null=True, blank=True, on_delete=models.SET_NULL, related_name='rolling_forecasts')
    as_of_date = models.DateField()
    bac_base = models.DecimalField(max_digits=20, decimal_places=3, default=0, help_text="Budget at completion (baseline)")
    actual_base = models.DecimalField(max_digits=20, decimal_places=3, default=0, help_text="Actual cost to date")
    cpi = models.DecimalField(max_digits=9, decimal_places=4, default=1, help_text="Cost Performance Index (EV/AC)")
    etc_base = models.DecimalField(max_digits=20, decimal_places=3, default=0, help_text="Estimate to complete")
    eac_base = models.DecimalField(max_digits=20, decimal_places=3, default=0, help_text="Estimate at completion (revised estimated cost)")
    method = models.CharField(choices=METHOD_CHOICES, max_length=20, default='evm_cpi')
    confidence = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)

    # WIP revised-estimate inputs (Phase 11, G1) — used only by the WIP methods above.
    percent_complete = models.DecimalField(max_digits=9, decimal_places=3, null=True, blank=True,
                                           help_text="Resulting % complete for WIP methods (0–100)")
    estimated_percent_complete = models.DecimalField(max_digits=9, decimal_places=3, null=True, blank=True,
                                                     help_text="Input for the percentage-complete method (0–100)")
    units_completed = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True,
                                          help_text="Input for the units-complete method (Σ WorkMeasurement cum qty)")
    units_budgeted = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True,
                                         help_text="Input for the units-complete method (Σ BOQ qty)")
    estimate_to_finish = models.DecimalField(max_digits=20, decimal_places=3, null=True, blank=True,
                                             help_text="Input for the cost-to-finish method (ETC)")

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL, related_name='created_rolling_forecasts'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Rolling Forecast"
        verbose_name_plural = "Rolling Forecasts"
        ordering = ['budget', '-as_of_date']
        indexes = [
            models.Index(fields=['budget', 'as_of_date']),
        ]

    def __str__(self):
        return f"Forecast[{self.method}] {self.budget.title} @ {self.as_of_date} | EAC {self.eac_base}"
