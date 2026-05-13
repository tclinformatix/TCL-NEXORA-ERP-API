"""
Accounting / Fixed Asset Depreciation Module
=============================================

Design contract
---------------
* asset_management.AssetCategory  – owns operational category data (code, type, defaults)
* asset_management.Asset          – owns master/physical asset data (all operational fields)

This module adds ONLY the accounting layer on top:

  AssetCategoryGLConfig    → GL accounts for a category (OneToOne → asset_management.AssetCategory)
  AssetDepreciationBook    → depreciation book per asset (ACCOUNTING / TAX / MANAGEMENT)
  AssetDepreciationSchedule→ pre-computed monthly rows; posted by posting service
  AssetAcquisition         → purchase GL event
  AssetDisposal            → disposal GL event
  AssetRevaluation         → IAS 16 revaluation
  AssetImpairment          → IAS 36 impairment
  AssetTransfer            → physical transfer record (thin wrapper)
  AssetDepreciationRevision→ IAS 8 prospective change-in-estimate
"""

import uuid
from decimal import Decimal

from django.db import models
from django.core.exceptions import ValidationError

from accounting.models import Account, FiscalPeriod, JournalEntry, Currency
from accounting.subsidiary_ledger_management.models import SubsidiaryEntity


# ─────────────────────────────────────────────────────────────────────────────
# Shared choice constants  (accounting-specific; richer than asset_management's)
# ─────────────────────────────────────────────────────────────────────────────

class DepreciationMethod(models.TextChoices):
    STRAIGHT_LINE       = 'STRAIGHT_LINE',       'Straight Line'
    DECLINING_BALANCE   = 'DECLINING_BALANCE',   'Declining Balance'
    DOUBLE_DECLINING    = 'DOUBLE_DECLINING',    'Double Declining Balance'
    SUM_OF_YEARS_DIGITS = 'SUM_OF_YEARS_DIGITS', 'Sum of Years Digits'
    UNITS_OF_PRODUCTION = 'UNITS_OF_PRODUCTION', 'Units of Production'


class DepreciationConvention(models.TextChoices):
    FULL_MONTH  = 'FULL_MONTH',  'Full Month'
    HALF_MONTH  = 'HALF_MONTH',  'Half Month'
    HALF_YEAR   = 'HALF_YEAR',   'Half Year'
    FULL_YEAR   = 'FULL_YEAR',   'Full Year'
    MID_QUARTER = 'MID_QUARTER', 'Mid-Quarter'
    ACTUAL_DAYS = 'ACTUAL_DAYS', 'Actual Days'


# ─────────────────────────────────────────────────────────────────────────────
# AssetCategoryGLConfig
# ─────────────────────────────────────────────────────────────────────────────

class AssetCategoryGLConfig(models.Model):
    """
    GL account mappings for an existing asset_management.AssetCategory.

    One-to-one: one GL config per category, per company (the category
    itself is already scoped to a company).

    AssetDepreciationBook resolves accounts by:
        book.asset_account  OR  book.asset.category.gl_config.asset_account
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    category = models.OneToOneField(
        'asset_management.AssetCategory',
        on_delete=models.CASCADE,
        related_name='gl_config',
    )

    # ── Balance Sheet accounts ─────────────────────────────────────────────
    asset_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name='gl_config_asset_accts',
        help_text='PPE / Fixed Asset account (Balance Sheet)',
    )
    accumulated_depreciation_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name='gl_config_accum_dep_accts',
        null=True, blank=True,
        help_text='Contra-asset: Accumulated Depreciation',
    )

    # ── P&L accounts ──────────────────────────────────────────────────────
    depreciation_expense_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name='gl_config_dep_exp_accts',
        null=True, blank=True,
        help_text='Depreciation Expense (Income Statement)',
    )
    impairment_loss_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name='gl_config_impairment_accts',
        null=True, blank=True,
    )
    gain_on_disposal_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name='gl_config_gain_disposal_accts',
        null=True, blank=True,
    )
    loss_on_disposal_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name='gl_config_loss_disposal_accts',
        null=True, blank=True,
    )

    # ── Equity / OCI ──────────────────────────────────────────────────────
    revaluation_surplus_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name='gl_config_reval_surplus_accts',
        null=True, blank=True,
        help_text='Revaluation Surplus — OCI / Equity (IAS 16)',
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = 'accounting'
        verbose_name = 'Asset Category GL Config'
        verbose_name_plural = 'Asset Category GL Configs'

    def __str__(self):
        return f"GL Config for {self.category}"


# ─────────────────────────────────────────────────────────────────────────────
# AssetDepreciationBook
# ─────────────────────────────────────────────────────────────────────────────

class AssetDepreciationBook(models.Model):
    """
    A depreciation 'book' for an asset_management.Asset.

    An asset may carry multiple books simultaneously:
    - ACCOUNTING  → IFRS/GAAP book (drives financial statements)
    - TAX         → local tax depreciation rules
    - MANAGEMENT  → internal / budget book

    GL account resolution (method helpers below):
        1. Book-level override (if set)
        2. asset.category.gl_config (AssetCategoryGLConfig)
        3. ValidationError if neither exists
    """

    class BookType(models.TextChoices):
        ACCOUNTING = 'ACCOUNTING', 'Accounting (IFRS/GAAP)'
        TAX        = 'TAX',        'Tax'
        MANAGEMENT = 'MANAGEMENT', 'Management'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    asset = models.ForeignKey(
        'asset_management.Asset',
        on_delete=models.CASCADE,
        related_name='depreciation_books',
    )
    book_name  = models.CharField(max_length=100)
    book_type  = models.CharField(max_length=15, choices=BookType.choices, default=BookType.ACCOUNTING)
    depreciation_method = models.CharField(max_length=30, choices=DepreciationMethod.choices)
    convention          = models.CharField(
        max_length=15, choices=DepreciationConvention.choices,
        default=DepreciationConvention.FULL_MONTH,
    )

    # ── Financial Basis ───────────────────────────────────────────────────
    cost_basis    = models.DecimalField(max_digits=18, decimal_places=2)
    salvage_value = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal('0.00'))
    useful_life_months = models.PositiveIntegerField(
        null=True, blank=True,
        help_text='Required for SL, DB, DDB, SYD methods',
    )
    useful_life_units = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True,
        help_text='Total expected units (Units of Production method only)',
    )
    declining_balance_rate = models.DecimalField(
        max_digits=6, decimal_places=4, null=True, blank=True,
        help_text='Rate multiplier: 1.5 = 150% DB, 2.0 = 200% (DDB)',
    )

    # ── GL Account Overrides (optional — falls back to gl_config) ─────────
    asset_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name='dep_book_asset_accts',
        null=True, blank=True,
    )
    accumulated_depreciation_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name='dep_book_accum_dep_accts',
        null=True, blank=True,
    )
    depreciation_expense_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name='dep_book_dep_exp_accts',
        null=True, blank=True,
    )

    # ── Running State (maintained by posting service) ─────────────────────
    current_book_value       = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal('0.00'))
    accumulated_depreciation = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal('0.00'))
    units_consumed           = models.DecimalField(max_digits=18, decimal_places=4, default=Decimal('0.0000'))

    # ── Status flags ──────────────────────────────────────────────────────
    is_primary            = models.BooleanField(default=False)
    is_active             = models.BooleanField(default=True)
    is_closed             = models.BooleanField(default=False)
    is_schedule_generated = models.BooleanField(default=False)

    # ── Currency / date range ─────────────────────────────────────────────
    currency   = models.ForeignKey(Currency, on_delete=models.PROTECT, null=True, blank=True)
    start_date = models.DateField(help_text='Usually the in-service / purchase date of the asset')
    end_date   = models.DateField(null=True, blank=True, help_text='Projected end — auto-set by schedule generator')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = 'accounting'
        indexes = [
            models.Index(fields=['asset', 'is_primary']),
            models.Index(fields=['asset', 'book_type']),
            models.Index(fields=['asset', 'is_closed']),
        ]
        verbose_name = 'Asset Depreciation Book'
        verbose_name_plural = 'Asset Depreciation Books'

    # ── GL account resolution ─────────────────────────────────────────────

    def _gl_config(self):
        try:
            return self.asset.category.gl_config
        except AssetCategoryGLConfig.DoesNotExist:
            return None

    def effective_asset_account(self):
        cfg = self._gl_config()
        return self.asset_account or (cfg.asset_account if cfg else None)

    def effective_accum_dep_account(self):
        cfg = self._gl_config()
        return self.accumulated_depreciation_account or (cfg.accumulated_depreciation_account if cfg else None)

    def effective_dep_exp_account(self):
        cfg = self._gl_config()
        return self.depreciation_expense_account or (cfg.depreciation_expense_account if cfg else None)

    def effective_gain_account(self):
        cfg = self._gl_config()
        return cfg.gain_on_disposal_account if cfg else None

    def effective_loss_account(self):
        cfg = self._gl_config()
        return cfg.loss_on_disposal_account if cfg else None

    def effective_impairment_account(self):
        cfg = self._gl_config()
        return cfg.impairment_loss_account if cfg else None

    def effective_revaluation_surplus_account(self):
        cfg = self._gl_config()
        return cfg.revaluation_surplus_account if cfg else None

    # ── Financial helpers ─────────────────────────────────────────────────

    def depreciable_base(self) -> Decimal:
        return self.cost_basis - self.salvage_value

    def remaining_life_months(self) -> int:
        posted = self.schedule_lines.filter(is_posted=True).count()
        return max((self.useful_life_months or 0) - posted, 0)

    def clean(self):
        if self.depreciation_method != DepreciationMethod.UNITS_OF_PRODUCTION:
            if not self.useful_life_months:
                raise ValidationError({'useful_life_months': 'Required for time-based depreciation methods.'})
        else:
            if not self.useful_life_units:
                raise ValidationError({'useful_life_units': 'Required for Units of Production method.'})

    def save(self, *args, **kwargs):
        if not self.pk:
            self.current_book_value = self.cost_basis
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.asset.asset_code} | {self.book_name} ({self.book_type})"


# ─────────────────────────────────────────────────────────────────────────────
# AssetDepreciationSchedule
# ─────────────────────────────────────────────────────────────────────────────

class AssetDepreciationSchedule(models.Model):
    """
    One row per depreciation period in the life of a book.
    Generated by DepreciationScheduleGenerator; posted monthly by
    AssetDepreciationPostingService.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    book = models.ForeignKey(
        AssetDepreciationBook, on_delete=models.CASCADE, related_name='schedule_lines',
    )
    period = models.ForeignKey(
        FiscalPeriod, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='depreciation_schedule_lines',
    )
    sequence_no = models.PositiveIntegerField()

    period_start_date = models.DateField()
    period_end_date   = models.DateField()

    opening_book_value       = models.DecimalField(max_digits=18, decimal_places=2)
    depreciation_amount      = models.DecimalField(max_digits=18, decimal_places=2)
    accumulated_depreciation = models.DecimalField(max_digits=18, decimal_places=2)
    closing_book_value       = models.DecimalField(max_digits=18, decimal_places=2)

    units_in_period = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True,
        help_text='Actual units consumed — must be set before posting UOP lines',
    )

    is_posted              = models.BooleanField(default=False)
    journal_entry          = models.ForeignKey(
        JournalEntry, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='depreciation_schedule_lines',
    )
    posted_at              = models.DateTimeField(null=True, blank=True)
    posted_by_display_name = models.CharField(max_length=255, blank=True, default='')

    is_revised     = models.BooleanField(default=False)
    revised_amount = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    revised_at     = models.DateTimeField(null=True, blank=True)

    class Meta:
        app_label = 'accounting'
        constraints = [
            models.UniqueConstraint(fields=['book', 'sequence_no'], name='uq_dep_schedule_book_seq'),
        ]
        ordering = ['book', 'sequence_no']
        indexes = [
            models.Index(fields=['book', 'is_posted']),
            models.Index(fields=['book', 'sequence_no']),
            models.Index(fields=['period']),
        ]
        verbose_name = 'Depreciation Schedule Line'
        verbose_name_plural = 'Depreciation Schedule Lines'

    def __str__(self):
        return (
            f"{self.book.asset.asset_code} | "
            f"Period {self.sequence_no} | "
            f"{self.period_start_date} → {self.period_end_date}"
        )


# ─────────────────────────────────────────────────────────────────────────────
# AssetAcquisition
# ─────────────────────────────────────────────────────────────────────────────

class AssetAcquisition(models.Model):
    """
    Financial record of the initial acquisition of an asset.
    One-to-one: an asset is acquired exactly once.
    GL: Dr Asset Account / Cr Payable or Cash.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    asset = models.OneToOneField(
        'asset_management.Asset',
        on_delete=models.CASCADE,
        related_name='accounting_acquisition',
    )

    acquisition_date  = models.DateField()
    purchase_price    = models.DecimalField(max_digits=18, decimal_places=2)
    freight_cost      = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal('0.00'))
    installation_cost = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal('0.00'))
    other_cost        = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal('0.00'))
    total_cost        = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal('0.00'))

    journal_entry = models.ForeignKey(
        JournalEntry, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='asset_acquisitions',
    )

    vendor_subsidiary_entity = models.ForeignKey(
        SubsidiaryEntity, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='asset_vendor_acquisitions',
    )
    vendor_name    = models.CharField(max_length=300, blank=True, default='')
    invoice_number = models.CharField(max_length=100, blank=True, default='')
    invoice_date   = models.DateField(null=True, blank=True)

    notes      = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'accounting'
        verbose_name = 'Asset Acquisition'
        verbose_name_plural = 'Asset Acquisitions'

    def save(self, *args, **kwargs):
        self.total_cost = (
            self.purchase_price + self.freight_cost +
            self.installation_cost + self.other_cost
        )
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Acquisition: {self.asset.asset_code} on {self.acquisition_date}"


# ─────────────────────────────────────────────────────────────────────────────
# AssetDisposal
# ─────────────────────────────────────────────────────────────────────────────

class AssetDisposal(models.Model):
    """
    Records the full disposal event of an asset.
    GL:
        Dr  Accumulated Depreciation (clear)
        Dr  Loss on Disposal (if any)
        Cr  Asset Account (gross cost)
        Dr  Cash/Receivable (proceeds, if sale)
        Cr  Gain on Disposal (if any)
    """

    class DisposalType(models.TextChoices):
        SALE      = 'SALE',      'Sale'
        WRITE_OFF = 'WRITE_OFF', 'Write Off'
        SCRAP     = 'SCRAP',     'Scrap'
        DONATE    = 'DONATE',    'Donation'
        EXCHANGE  = 'EXCHANGE',  'Exchange / Trade-In'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    asset        = models.OneToOneField(
        'asset_management.Asset',
        on_delete=models.CASCADE,
        related_name='accounting_disposal',
    )
    disposal_date = models.DateField()
    disposal_type = models.CharField(max_length=15, choices=DisposalType.choices)

    gross_cost_at_disposal               = models.DecimalField(max_digits=18, decimal_places=2)
    accumulated_depreciation_at_disposal = models.DecimalField(max_digits=18, decimal_places=2)
    book_value_at_disposal               = models.DecimalField(max_digits=18, decimal_places=2)
    proceeds                             = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal('0.00'))
    gain_loss                            = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal('0.00'))

    journal_entry = models.ForeignKey(
        JournalEntry, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='asset_disposals',
    )
    buyer_subsidiary_entity = models.ForeignKey(
        SubsidiaryEntity, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='asset_purchases',
    )
    buyer_name = models.CharField(max_length=300, blank=True, default='')
    notes      = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'accounting'
        verbose_name = 'Asset Disposal'
        verbose_name_plural = 'Asset Disposals'

    def save(self, *args, **kwargs):
        self.gain_loss = self.proceeds - self.book_value_at_disposal
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Disposal [{self.disposal_type}]: {self.asset.asset_code} on {self.disposal_date}"


# ─────────────────────────────────────────────────────────────────────────────
# AssetRevaluation
# ─────────────────────────────────────────────────────────────────────────────

class AssetRevaluation(models.Model):
    """
    IAS 16 revaluation model.
    Upward   → Dr Asset / Cr Revaluation Surplus (OCI)
    Downward → Dr Revaluation Surplus (if balance) then Dr P&L / Cr Asset
    """

    class RevaluationType(models.TextChoices):
        UPWARD   = 'UPWARD',   'Upward Revaluation'
        DOWNWARD = 'DOWNWARD', 'Downward Revaluation'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    asset = models.ForeignKey(
        'asset_management.Asset',
        on_delete=models.CASCADE,
        related_name='accounting_revaluations',
    )
    book             = models.ForeignKey(AssetDepreciationBook, on_delete=models.CASCADE, related_name='revaluations')
    revaluation_date = models.DateField()
    revaluation_type = models.CharField(max_length=10, choices=RevaluationType.choices)

    previous_gross_value              = models.DecimalField(max_digits=18, decimal_places=2)
    new_gross_value                   = models.DecimalField(max_digits=18, decimal_places=2)
    adjustment_to_gross               = models.DecimalField(max_digits=18, decimal_places=2)

    previous_accumulated_depreciation = models.DecimalField(max_digits=18, decimal_places=2)
    new_accumulated_depreciation      = models.DecimalField(max_digits=18, decimal_places=2)
    adjustment_to_accum_dep           = models.DecimalField(max_digits=18, decimal_places=2)

    new_book_value = models.DecimalField(max_digits=18, decimal_places=2)

    journal_entry = models.ForeignKey(
        JournalEntry, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='asset_revaluations',
    )
    reason     = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'accounting'
        verbose_name = 'Asset Revaluation'
        verbose_name_plural = 'Asset Revaluations'
        indexes = [models.Index(fields=['asset', 'revaluation_date'])]

    def __str__(self):
        return f"Revaluation [{self.revaluation_type}]: {self.asset.asset_code} on {self.revaluation_date}"


# ─────────────────────────────────────────────────────────────────────────────
# AssetImpairment
# ─────────────────────────────────────────────────────────────────────────────

class AssetImpairment(models.Model):
    """
    IAS 36 impairment.
    GL: Dr Impairment Loss / Cr Accumulated Impairment.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    asset = models.ForeignKey(
        'asset_management.Asset',
        on_delete=models.CASCADE,
        related_name='accounting_impairments',
    )
    book            = models.ForeignKey(AssetDepreciationBook, on_delete=models.CASCADE, related_name='impairments')
    impairment_date = models.DateField()

    carrying_amount_before = models.DecimalField(max_digits=18, decimal_places=2)
    recoverable_amount     = models.DecimalField(
        max_digits=18, decimal_places=2,
        help_text='Higher of Value in Use and Fair Value Less Costs to Sell (IAS 36)',
    )
    impairment_loss = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal('0.00'))

    journal_entry = models.ForeignKey(
        JournalEntry, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='asset_impairments',
    )
    reason     = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'accounting'
        verbose_name = 'Asset Impairment'
        verbose_name_plural = 'Asset Impairments'

    def save(self, *args, **kwargs):
        self.impairment_loss = max(
            Decimal('0.00'),
            self.carrying_amount_before - self.recoverable_amount,
        )
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Impairment: {self.asset.asset_code} on {self.impairment_date} | Loss: {self.impairment_loss}"


# ─────────────────────────────────────────────────────────────────────────────
# AssetTransfer
# ─────────────────────────────────────────────────────────────────────────────

class AssetTransfer(models.Model):
    """
    Accounting record of a physical asset transfer.
    Operational transfer details live in asset_management; this exists only
    when a GL movement is needed (e.g. inter-company / inter-cost-centre).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    asset         = models.ForeignKey(
        'asset_management.Asset',
        on_delete=models.CASCADE,
        related_name='accounting_transfers',
    )
    transfer_date = models.DateField()

    from_location       = models.CharField(max_length=300, blank=True, default='')
    to_location         = models.CharField(max_length=300, blank=True, default='')
    from_department     = models.CharField(max_length=200, blank=True, default='')
    to_department       = models.CharField(max_length=200, blank=True, default='')
    from_custodian_name = models.CharField(max_length=300, blank=True, default='')
    to_custodian_name   = models.CharField(max_length=300, blank=True, default='')

    journal_entry = models.ForeignKey(
        JournalEntry, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='asset_transfers',
    )
    notes      = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'accounting'
        verbose_name = 'Asset Transfer'
        verbose_name_plural = 'Asset Transfers'
        ordering = ['-transfer_date']

    def __str__(self):
        return f"Transfer: {self.asset.asset_code} on {self.transfer_date}"


# ─────────────────────────────────────────────────────────────────────────────
# AssetDepreciationRevision
# ─────────────────────────────────────────────────────────────────────────────

class AssetDepreciationRevision(models.Model):
    """
    IAS 8 prospective change-in-estimate.
    Records before/after values; triggers DepreciationScheduleGenerator.regenerate_from_period().
    """

    class RevisionType(models.TextChoices):
        USEFUL_LIFE_CHANGE   = 'USEFUL_LIFE_CHANGE',   'Useful Life Change'
        METHOD_CHANGE        = 'METHOD_CHANGE',        'Method Change'
        SALVAGE_VALUE_CHANGE = 'SALVAGE_VALUE_CHANGE', 'Salvage Value Change'
        COST_ADJUSTMENT      = 'COST_ADJUSTMENT',      'Cost Adjustment'

    id            = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    book          = models.ForeignKey(AssetDepreciationBook, on_delete=models.CASCADE, related_name='revisions')
    revision_date = models.DateField()
    revision_type = models.CharField(max_length=25, choices=RevisionType.choices)
    effective_from_period = models.ForeignKey(
        FiscalPeriod, on_delete=models.PROTECT, related_name='dep_revisions',
    )

    previous_value = models.CharField(max_length=100)
    new_value      = models.CharField(max_length=100)

    reason     = models.TextField(blank=True, default='')
    notes      = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = 'accounting'
        verbose_name = 'Depreciation Revision'
        verbose_name_plural = 'Depreciation Revisions'
        ordering = ['-revision_date']

    def __str__(self):
        return f"Revision [{self.revision_type}]: {self.book} on {self.revision_date}"
