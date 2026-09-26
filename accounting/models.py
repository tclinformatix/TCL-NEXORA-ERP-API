from datetime import date, datetime

from django.db import models,transaction
from django.db.models import Q
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey
from django.core.validators import MinValueValidator, MaxValueValidator, RegexValidator
from django.forms import ValidationError
from django.utils import timezone

from cost_center.models import CostCenter
from accounting.subsidiary_ledger_management.models import SubLedgerStrictness,SubsidiaryEntity,AccountSubLedgerPolicy
from snapshot.models import CompanyModelSnapShot,LocationModelSnapshot
import uuid,re
from system_manager.utils.model_utils import ModelSettings
# Create your models here.

class Currency(models.Model):
    company=models.ForeignKey(CompanyModelSnapShot,on_delete=models.SET_NULL,related_name='currencies',null=True)
    code=models.CharField(max_length=10,help_text="BDT, USD, INR etc")
    name=models.CharField(max_length=50)
    symbol=models.CharField(max_length=10)
    precision=models.PositiveSmallIntegerField(default=2,help_text="Number of decimal places")

    created_at = models.DateTimeField(auto_now_add=True,null=True,blank=True)
    updated_at = models.DateTimeField(auto_now=True,null=True,blank=True)
    
    class Meta:
        verbose_name='Currency'
        verbose_name_plural='Currencies'
        unique_together = ('company','code')
        indexes = [
            models.Index(fields=['code','company']),
        ]
    
    def __str__(self):
        return f"Currency - ID: {self.id} - Code: {self.code} - Currency Name: {self.name} for {self.company.company_name or 'Unknown'}"
class FxRate(models.Model):
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    company=models.ForeignKey(CompanyModelSnapShot,on_delete=models.SET_NULL,related_name='fx_rates',null=True)
    from_currency=models.ForeignKey(Currency,on_delete=models.CASCADE,related_name='fx_rates_from')
    to_currency=models.ForeignKey(Currency,on_delete=models.CASCADE,related_name='fx_rates_to')
    rate=models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES)
    date=models.DateField(auto_now_add=True)
    
    class Meta:
        verbose_name='Foreign Exchange Rate'
        verbose_name_plural='Foreign Exchange Rates'
        indexes = [
            models.Index(fields=['from_currency']),
            models.Index(fields=['to_currency']),
            models.Index(fields=['date']),
        ]
        unique_together = ('company','from_currency', 'to_currency', 'date')
    
    def __str__(self):
        return f"FX Rate - ID: {self.id} - {self.from_currency.code} to {self.to_currency.code} at Rate:{self.rate} on {self.date} for {self.company.company_name or 'Unknown'}"
class FiscalYear(models.Model):
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    company=models.ForeignKey(CompanyModelSnapShot,on_delete=models.DO_NOTHING,related_name='fiscal_years')
    start_date=models.DateField()
    end_date=models.DateField()
    is_active=models.BooleanField(default=False)
    is_closed=models.BooleanField(default=False)
    
    class Meta:
        verbose_name='Fiscal Year'
        verbose_name_plural='Fiscal Years'
        indexes = [
            models.Index(fields=['company']),
            models.Index(fields=['start_date']),
            models.Index(fields=['end_date']),
        ]
        constraints = [
            # start_date <= end_date
            models.CheckConstraint(
                check=Q(start_date__lte=models.F('end_date')),
                name='fy_start_lte_end',
            ),
            # Only one active FiscalYear per company
            models.UniqueConstraint(
                fields=['company', 'is_active'],
                condition=Q(is_active=True),
                name='uniq_active_fy_per_company',
            ),
        ]
    
    def __str__(self):
        return f"Fiscal Year: {self.start_date} to {self.end_date}"
    
    def clean(self):
        errors = {}

        # 1) start <= end (DB has a check; keep app-level message too)
        if self.start_date and self.end_date and self.start_date > self.end_date:
            errors['end_date'] = "End date must be on or after start date."

        # 2) Overlap prevention within the same company
        # Overlap rule: (A.start <= B.end) AND (A.end >= B.start)
        if self.start_date and self.end_date:
            overlap_qs = FiscalYear.objects.filter(
                company=self.company,
                start_date__lte=self.end_date,
                end_date__gte=self.start_date,
            ).exclude(pk=self.pk)
            if overlap_qs.exists():
                msg = "This fiscal year overlaps with another fiscal year for the same company."
                errors['start_date'] = msg
                errors['end_date'] = msg

        # 3) Consistency between flags
        if self.is_closed and self.is_active:
            errors['is_active'] = "A closed fiscal year cannot be active."

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        self.full_clean()  # enforce validations on all save paths
        return super().save(*args, **kwargs)

    @classmethod
    def find_year_for_date(cls, *, company, on_date):
        return cls.objects.filter(
            company=company,
            start_date__lte=on_date,
            end_date__gte=on_date,
        ).first()

    @classmethod
    def label_for(cls, company, tx_date) -> int:
        """
        The year label a document dated ``tx_date`` numbers under.

        The fiscal year runs July -> June, so a calendar year splits one in half.
        Numbering follows the fiscal year and labels it by its END year:
        2025-07-01..2026-06-30 is 2026. Falls back to the calendar year when no
        fiscal year covers the date, because a number still has to be issued.
        """
        fy = cls.find_year_for_date(company=company, on_date=tx_date)
        return fy.end_date.year if fy else tx_date.year


class FiscalPeriod(models.Model):
    STATUS_CHOICES = [
        ('OPEN', 'Open'),
        ('CLOSED', 'Closed'),
        ('LOCKED', 'Locked'),
    ]
    
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    fiscal_year=models.ForeignKey(FiscalYear,on_delete=models.CASCADE,related_name='fiscal_periods')
    name=models.CharField(max_length=100)
    start_date=models.DateField()
    end_date=models.DateField()
    status=models.CharField(max_length=10,choices=STATUS_CHOICES,default='OPEN')
    
    class Meta:
        verbose_name='Fiscal Period'
        verbose_name_plural='Fiscal Periods'
        indexes = [
            models.Index(fields=['fiscal_year']),
            models.Index(fields=['start_date']),
            models.Index(fields=['end_date']),
        ]
        constraints = [
            # One period name per fiscal year
            models.UniqueConstraint(
                fields=['fiscal_year', 'name'],
                name='uniq_period_name_per_fiscal_year'
            ),
        ]
    
    def __str__(self):
        return f"Fiscal Period: {self.name} ({self.start_date} to {self.end_date})"
    
    def clean(self):
        errors = {}

        # 1) start <= end
        if self.start_date and self.end_date and self.start_date > self.end_date:
            errors['end_date'] = "End date must be on or after start date."

        # We need fiscal_year to continue other checks
        if not self.fiscal_year_id:
            if errors:
                raise ValidationError(errors)
            return

        fy = self.fiscal_year

        # 2) period must be fully inside fiscal year
        if self.start_date and self.start_date < fy.start_date:
            errors['start_date'] = "Start date must be within the fiscal year."
        if self.end_date and self.end_date > fy.end_date:
            errors['end_date'] = "End date must be within the fiscal year."

        # 3) no overlap with other periods in the same fiscal year
        # overlap condition: (A.start <= B.end) AND (A.end >= B.start)
        if self.start_date and self.end_date:
            overlapping = FiscalPeriod.objects.filter(
                fiscal_year=fy,
                start_date__lte=self.end_date,
                end_date__gte=self.start_date,
            ).exclude(pk=self.pk)

            if overlapping.exists():
                errors['start_date'] = "This period overlaps with another fiscal period in the same fiscal year."
                errors['end_date'] = "This period overlaps with another fiscal period in the same fiscal year."

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        # Ensure full validation on save
        self.full_clean()
        return super().save(*args, **kwargs)
    
    @classmethod
    def find_for_date(cls, *, company, on_date, require_open=True):
        """
        Return the FiscalPeriod for `company` that covers `on_date`.
        If `require_open=True`, only consider periods with status='OPEN'.
        Raises ValidationError if not found (or multiple found, which shouldn't happen).
        """
        if not company or not on_date:
            raise ValidationError("Both company and on_date are required.")

        qs = cls.objects.filter(
            fiscal_year__company=company,
            fiscal_year__start_date__lte=on_date,
            fiscal_year__end_date__gte=on_date,
            start_date__lte=on_date,
            end_date__gte=on_date,
        )
        if require_open:
            qs = qs.filter(status='OPEN')

        period = qs.first()
        if not period:
            raise ValidationError(f"No fiscal period found for {on_date} for this company.")
        return period
    
class CompanyAccountingConfig(models.Model):
    """Configuration settings for company's accounting system"""
    
    CODE_FORMAT_CHOICES = [
        ('HIERARCHICAL', 'Hierarchical (1000, 1100, 1110)'),
        ('SEQUENTIAL', 'Sequential (1000, 1001, 1002)'),
    ]
    
    SPACING_STRATEGY_CHOICES = [
        ('SMALL', 'Small Spacing (10)'),
        ('MEDIUM', 'Medium Spacing (100)'),
        ('LARGE', 'Large Spacing (1000)'),
        ('INTELLIGENT', 'Intelligent (Auto-adjust based on level)'),
    ]
    
    COA_TYPE_CHOICES = [
        ('SINGLE', 'Single COA'),
        ('MULTIPLE', 'Multiple COA'),
    ]
    
    COA_ENTITY_TYPE_CHOICES = [
        ('LOCATION/BRANCH', 'Location/Branch'),
        ('SISTER_CONCERN', 'Sister Concern'),
        ('PROJECT', 'Project'),
        ('DEPARTMENT', 'Department'),
        ('COST_CENTER', 'Cost Center'),
    ]
    
    company = models.OneToOneField(
        CompanyModelSnapShot,
        on_delete=models.CASCADE,
        related_name='accounting_config',
        primary_key=True
    )
    
    # COA Setup Type
    coa_type = models.CharField(
        max_length=20,
        choices=COA_TYPE_CHOICES,
        default='SINGLE',
        help_text='Single or Multiple COA setup'
    )
    
    # Multiple COA Entity Type
    coa_entity_type = models.CharField(
        max_length=20,
        choices=COA_ENTITY_TYPE_CHOICES,
        blank=True,
        null=True,
        help_text='Type of entity used for Multiple COA (Location, Sister Concern, etc.)'
    )
    
    # Multiple COA Settings
    sync_depth = models.PositiveIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(10)],
        help_text='Hierarchy depth to sync with mother COA (0 = no sync, only for multiple COA)'
    )
    
    # Code Generation Settings
    code_format = models.CharField(
        max_length=20,
        choices=CODE_FORMAT_CHOICES,
        default='HIERARCHICAL',
        help_text='Format for account code generation'
    )
    
    spacing_strategy = models.CharField(
        max_length=20,
        choices=SPACING_STRATEGY_CHOICES,
        default='INTELLIGENT',
        help_text='How to space account codes at different levels'
    )
    
    max_hierarchy_depth = models.PositiveIntegerField(
        default=5,
        validators=[MinValueValidator(2), MaxValueValidator(10)],
        help_text='Maximum allowed hierarchy depth (2-10)'
    )
    
    # Account Settings
    allow_transactions_on_header = models.BooleanField(
        default=False,
        help_text='Allow direct transactions on header accounts'
    )
    
    enforce_parent_type_match = models.BooleanField(
        default=True,
        help_text='Child accounts must have same type as parent'
    )
    
    # Fiscal Year Settings
    fiscal_year_start_month = models.PositiveIntegerField(
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(12)],
        help_text='Month when fiscal year starts (1-12)'
    )
    
    fiscal_year_start_day = models.PositiveIntegerField(
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(31)],
        help_text='Day when fiscal year starts (1-31)'
    )
    
    currency = models.OneToOneField(
        Currency,
        on_delete=models.SET_NULL,
        null=True,
        related_name='company_configurations'
    )
    
    enable_multi_currency = models.BooleanField(
        default=False,
        help_text='Enable multi-currency support'
    )
    
    # Cheque Settings
    enable_auto_page_select_for_cheques=models.BooleanField(null=False,blank=False,default=False)
    
    
    # Template Settings
    industry_template = models.CharField(
        max_length=50,
        blank=True,
        help_text='Industry template used for initial setup'
    )
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Accounting Configuration"
        verbose_name_plural = "Accounting Configurations"

    def __str__(self):
        return f"Company Accounting Config for {self.company.company_name or 'Unknown'} - {self.coa_type}"
    
    def clean(self):
        """Validate configuration"""
        # Validate COA type settings
        if self.coa_type == 'MULTIPLE':
            if not self.coa_entity_type:
                raise ValidationError(
                    "COA Entity Type is required for Multiple COA setup"
                )
        
        if self.coa_type == 'SINGLE':
            if self.coa_entity_type:
                raise ValidationError(
                    "COA Entity Type should not be set for Single COA setup"
                )
            if self.sync_depth > 0:
                raise ValidationError(
                    "Sync depth is only applicable for Multiple COA setup"
                )
    
    def get_spacing_value(self, level):
        """Get intelligent spacing based on hierarchy level"""
        if self.spacing_strategy == 'INTELLIGENT':
            spacing_map = {
                0: 10000, # Added extra 0
                1: 1000,  # Added extra 0
            }
            return spacing_map.get(level, 10)
        elif self.spacing_strategy == 'SMALL':
            return 10
        elif self.spacing_strategy == 'MEDIUM':
            return 100
        elif self.spacing_strategy == 'LARGE':
            return 1000
        return 100

class Account(models.Model):
    """Chart of Accounts model with hierarchical structure supporting single and multiple COA"""
    
    USER_TYPE_CHOICES = (
        ('DJANGO_AUTH', 'Django Auth User'),
        ('HRM_USER', 'HRM User'),
        ('CLI', 'Command Line Interface'),
        ('BULK_IMPORT', 'Bulk Import Tool'),
        ('SYSTEM','System')
    )
    
    ACCOUNT_TYPES = [
        ('ASSET', 'Asset'),
        ('LIABILITY', 'Liability'),
        ('EQUITY', 'Equity'),
        ('REVENUE', 'Revenue'),
        ('EXPENSE', 'Expense'),
        ('EQUITY & LIABILITIES', 'Equity & Liabilities'),
        ('INCOME', 'Income'),
        ('EXPENDITURE', 'Expenditure'), 
    ]
    
    # Root account code starting points for each type
    ACCOUNT_TYPE_PREFIXES = {
        'ASSET': '1',
        'EQUITY & LIABILITIES': '2',
        'INCOME': '3',
        'EXPENDITURE': '4',
        'LIABILITY': '5',
        'EQUITY': '6',
        'REVENUE': '7',
        'EXPENSE': '8',
    }
    
    # Entity type prefixes for reference_id
    ENTITY_TYPE_PREFIXES = {
        'LOCATION': 'L',
        'SISTER_CONCERN': 'SC',
        'PROJECT': 'P',
        'DEPARTMENT': 'D',
        'COST_CENTER': 'CC',
    }

    company = models.ForeignKey(
        CompanyModelSnapShot,
        on_delete=models.CASCADE,
        related_name='accounts'
    )
    
    # Generic Foreign Key for COA Entity (can be Location, Sister Concern, Project, etc.)
    coa_entity_type = models.CharField(
        max_length=20,
        blank=True,
        default='',
        help_text='Type of entity this COA belongs to (LOCATION, SISTER_CONCERN, PROJECT, etc.)'
    )
    
    coa_entity_content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        related_name='coa_accounts',
        null=True,
        blank=True,
        help_text='Content type of the COA entity'
    )
    
    coa_entity_id = models.CharField(
        max_length=255,
        blank=True,
        default='',
        help_text='ID of the COA entity'
    )
    
    coa_entity = GenericForeignKey('coa_entity_content_type', 'coa_entity_id')
    
    # Cached entity name for performance
    coa_entity_name = models.CharField(
        max_length=255,
        blank=True,
        default='',
        help_text='Cached name of the COA entity'
    )
    
    # Reference ID with entity type prefix (e.g., "L1", "SC2", "P5")
    reference_id = models.CharField(
        max_length=20,
        blank=True,
        default='',
        help_text='Composite identifier with entity type prefix (e.g., L1, SC2, P5). Empty for mother COA'
    )
    
    # Mother Account Reference (for synced accounts in multiple COA)
    mother_account = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='child_coa_accounts',
        help_text='Reference to mother COA account (for synced accounts)'
    )
    
    is_synced_from_mother = models.BooleanField(
        default=False,
        help_text='Whether this account is synced from mother COA'
    )
    
    code = models.CharField(
        max_length=30,
        blank=True,
        validators=[RegexValidator(
            regex=r'^[A-Z0-9]+$',
            message='Account code must contain only uppercase letters and numbers'
        )],
        help_text='Auto-generated hierarchical code with reference_id prefix'
    )
    
    name = models.CharField(max_length=200)
    
    account_type = models.CharField(
        max_length=20,
        choices=ACCOUNT_TYPES
    )
    
    normal_balance = models.CharField(
        max_length=10,
        choices=[('DEBIT', 'Debit'), ('CREDIT', 'Credit'), ('', '')],
        default=''
    )
    
    parent = models.ForeignKey(
        'self',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='children',
        help_text='Parent account for hierarchical structure'
    )
    
    description = models.TextField(blank=True)
    
    is_active = models.BooleanField(
        default=True,
        help_text='Inactive accounts cannot be used in new transactions'
    )
    
    is_header = models.BooleanField(
        default=False,
        help_text='Header accounts group sub-accounts'
    )
    
    # Audit fields
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    # Generic Foreign Key for created_by_user
    created_by_user_type = models.CharField(
        max_length=20,
        choices=USER_TYPE_CHOICES,
        help_text="Type of user who performed the action"
    )
    created_by_user_content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        related_name='account_created_by_users',
        null=True,
        blank=True
    )
    created_by_user_id = models.CharField(
        max_length=255,
        null=True,
        blank=True
    )
    created_by_user = GenericForeignKey('created_by_user_content_type', 'created_by_user_id')
    created_by_user_display_name = models.CharField(
        max_length=255,
        null=True,
        blank=True
    )
    
    # Generic Foreign Key for updated_by_user
    updated_by_user_type = models.CharField(
        max_length=20,
        choices=USER_TYPE_CHOICES,
        help_text="Type of user who performed the action"
    )
    updated_by_user_content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        related_name='account_updated_by_users',
        null=True,
        blank=True
    )
    updated_by_user_id = models.CharField(
        max_length=255,
        null=True,
        blank=True
    )
    updated_by_user = GenericForeignKey('updated_by_user_content_type', 'updated_by_user_id')
    updated_by_user_display_name = models.CharField(
        max_length=255,
        null=True,
        blank=True
    )

    class Meta:
        ordering = ['company', 'code']
        unique_together = [
            ['company', 'code'],
        ]
        indexes = [
            models.Index(fields=['company', 'code']),
            models.Index(fields=['company', 'account_type']),
            models.Index(fields=['company', 'parent']),
            models.Index(fields=['company', 'coa_entity_type', 'coa_entity_id']),
            models.Index(fields=['company', 'reference_id']),
            models.Index(fields=['mother_account']),
        ]

    def __str__(self):
        coa_identifier = self._get_coa_identifier()
        return f"Account - Code: {self.code} - Name: {self.name} - {coa_identifier} - Path: {self.get_full_path()} for {self.company.company_name or 'Unknown'}"
    
    def _get_coa_identifier(self):
        """Get COA identifier string"""
        if self.coa_entity_type and self.coa_entity_name:
            return f"{self.coa_entity_type}: {self.coa_entity_name}"
        return "Mother COA"
    
    def get_config(self):
        """Get company's accounting configuration"""
        config, created = CompanyAccountingConfig.objects.get_or_create(
            company=self.company
        )
        return config
    
    def is_mother_coa(self):
        """Check if this account belongs to mother COA"""
        return not self.coa_entity_type and not self.reference_id
    
    def split_reference(self,ref):
        prefix = re.findall(r'[A-Za-z]+', ref)[0]
        number = int(re.findall(r'\d+', ref)[0])
        return prefix, number
    
    def get_entity_number(self,coa_entity_type,coa_entity_id):
        """
        Generates the entity number
        """

        existing_accounts = Account.objects.filter(company=self.company,
                                                    coa_entity_type = coa_entity_type
                                                    ).order_by('-reference_id')
        exisiting_entity_id = existing_accounts.filter(coa_entity_id = coa_entity_id)
        if exisiting_entity_id:
            return self.split_reference(exisiting_entity_id.first().reference_id)[1]
        else:
            try:
                return self.split_reference(existing_accounts.first().reference_id)[1] + 1
            except:
                return 0

    
    def generate_reference_id(self, entity_type, entity_number):
        """
        Generate reference ID with entity type prefix
        Examples: L1, L2 (Location), SC1, SC2 (Sister Concern), P1, P2 (Project)
        """
        prefix = self.ENTITY_TYPE_PREFIXES.get(entity_type, 'X')
        return f"{prefix}{entity_number}"
    
    def get_reference_prefix(self):
        """Get the reference ID prefix for code generation"""
        if self.reference_id:
            return self.reference_id
        return ''

    def _numeric_part(self, code, prefix):
        """Return the integer numeric part of a code (stripping the reference prefix), or None."""
        numeric = code.replace(prefix, '', 1) if prefix else code
        return int(numeric) if numeric.isdigit() else None

    def _next_free_code(self, start_int, prefix, step):
        """
        Return the first code at/after ``start_int`` (stepping by ``step``) that is
        not already used by another account in this company.

        Account codes are unique per ``(company, code)`` regardless of where they
        sit in the tree, so a scope-local candidate can still collide with an
        account in a different subtree — probe forward until we find a free slot.
        """
        step = step or 1
        candidate_int = start_int
        for _ in range(100000):
            candidate = f"{prefix}{candidate_int}"
            exists = Account.objects.filter(
                company=self.company, code=candidate
            ).exclude(pk=self.pk).exists()
            if not exists:
                return candidate
            candidate_int += step
        raise ValidationError(
            "Unable to auto-generate a unique account code. Please set the code manually."
        )

    def generate_code(self):
        """Generate hierarchical account code with reference_id prefix"""
        config = self.get_config()
        prefix = self.get_reference_prefix()

        if self.parent:
            # Child account: increment from the highest existing sibling.
            current_level = self.get_level()
            spacing = config.get_spacing_value(current_level)

            siblings = Account.objects.filter(
                company=self.company,
                parent=self.parent,
                coa_entity_type=self.coa_entity_type,
                coa_entity_id=self.coa_entity_id,
                reference_id=self.reference_id
            ).exclude(pk=self.pk)

            parent_code_int = self._numeric_part(self.parent.code, prefix) or 0

            # Highest sibling by NUMERIC value — string ordering is unreliable
            # (e.g. "1020" sorts above "10100"), which previously produced collisions.
            sibling_ints = [
                n for n in (self._numeric_part(s.code, prefix) for s in siblings) if n is not None
            ]
            if sibling_ints:
                start_int = max(sibling_ints) + spacing
            else:
                # First child: offset from the parent code.
                parent_level = current_level - 1
                parent_spacing = config.get_spacing_value(parent_level)
                start_int = parent_code_int + (parent_spacing // 10)
            step = spacing
        else:
            # Root account: use type prefix with reference_id.
            type_prefix = self.ACCOUNT_TYPE_PREFIXES.get(self.account_type, '9')
            spacing = config.get_spacing_value(0)

            roots = Account.objects.filter(
                company=self.company,
                account_type=self.account_type,
                parent__isnull=True,
                coa_entity_type=self.coa_entity_type,
                coa_entity_id=self.coa_entity_id,
                reference_id=self.reference_id
            ).exclude(pk=self.pk)

            root_ints = [
                n for n in (self._numeric_part(a.code, prefix) for a in roots) if n is not None
            ]
            if root_ints:
                start_int = max(root_ints) + spacing
            else:
                start_int = int(f"{type_prefix}000")
            step = spacing

        # Guarantee the generated code is actually free for this company.
        return self._next_free_code(start_int, prefix, step)

    def clean(self):
        """Validate account data with configuration rules"""
        config = self.get_config()
        
        # Validate COA type configuration
        if config.coa_type == 'SINGLE':
            if self.coa_entity_type or self.coa_entity_id or self.reference_id:
                raise ValidationError(
                    "COA entity and reference ID should not be set for Single COA setup"
                )
        
        if config.coa_type == 'MULTIPLE':
            # Mother COA validation
            if self.is_mother_coa() and (self.coa_entity_type or self.coa_entity_id or self.reference_id):
                raise ValidationError(
                    "Mother COA accounts should not have entity type, entity ID, or reference ID"
                )
            
            # Child COA validation
            if not self.is_mother_coa():
                if not self.coa_entity_type or not self.coa_entity_id or not self.reference_id:
                    raise ValidationError(
                        "COA entity type, entity ID, and reference ID are required for non-mother COA accounts"
                    )
                
                # Validate entity type matches config
                if self.coa_entity_type != config.coa_entity_type:
                    raise ValidationError(
                        f"COA entity type must be {config.coa_entity_type} as per company configuration"
                    )
        
        # Ensure parent account belongs to same company and same COA
        if self.parent:
            if self.parent.company != self.company:
                raise ValidationError("Parent account must belong to the same company")
            
            if self.parent.coa_entity_type != self.coa_entity_type:
                raise ValidationError("Parent account must belong to the same COA entity type")
            
            if self.parent.coa_entity_id != self.coa_entity_id:
                raise ValidationError("Parent account must belong to the same COA entity")
            
            if self.parent.reference_id != self.reference_id:
                raise ValidationError("Parent account must have the same reference_id")
        
        # Ensure parent account is of same type (if enforced)
        if config.enforce_parent_type_match:
            if self.parent and self.parent.account_type != self.account_type:
                raise ValidationError("Parent account must be of the same account type")
        
        # Prevent self-referencing
        if self.parent == self:
            raise ValidationError("An account cannot be its own parent")
        
        # Check hierarchy depth limit
        current_level = self.get_level()
        if current_level >= config.max_hierarchy_depth:
            raise ValidationError(
                f"Maximum hierarchy depth of {config.max_hierarchy_depth} levels exceeded"
            )
        
        # Validate mother account reference
        if self.mother_account:
            if not self.mother_account.is_mother_coa():
                raise ValidationError("Mother account reference must point to a mother COA account")
            
            if self.mother_account.company != self.company:
                raise ValidationError("Mother account must belong to the same company")

    def save(self, *args, **kwargs):
        #save reference_id if enabled multiple COA
        config = self.get_config()
        if config.coa_type == 'SINGLE':
            self.coa_entity_type = ''
            self.coa_entity_id = ''
            self.reference_id = ''
            self.coa_entity_content_type = None
        else: 
            #MULTIPLE COA
            if self.is_mother_coa():
                self.coa_entity_type = ''
                self.coa_entity_id = ''
                self.reference_id = ''
                self.coa_entity_content_type = None

            else:
                entity_number = self.get_entity_number(self.coa_entity_type,self.coa_entity_id)
                self.reference_id = self.generate_reference_id(self.coa_entity_type,entity_number)
                entity_instance = self.get_coa_entity_instance(self.coa_entity_type,self.coa_entity_id)
                if entity_instance is not None:
                    self.coa_entity_content_type = ContentType.objects.get_for_model(entity_instance)
                else:
                    self.coa_entity_content_type = None

        # Auto-generate code if not provided
        if not self.code:
            self.code = self.generate_code()
        
        self.full_clean()
        super().save(*args, **kwargs)

    def get_coa_entity_instance(self,coa_entity_type,coa_entity_id):

        if coa_entity_type == 'LOCATION':
            return LocationModelSnapshot.objects.get(id=coa_entity_id)
        elif coa_entity_type == 'SISTER_CONCERN':
            return None #TODO
        elif coa_entity_type == 'PROJECT':
            return None #TODO
        elif coa_entity_type == 'DEPARTMENT':
            return None
        elif coa_entity_type == 'COST_CENTER':
            return None
        else:
            return None

    def get_full_path(self):
        """Get the full hierarchical path of the account"""
        path = [self.name]
        parent = self.parent
        while parent:
            path.insert(0, parent.name)
            parent = parent.parent
        return ' > '.join(path)

    def get_level(self):
        """Get the hierarchy level of the account (0 for root accounts)"""
        level = 0
        parent = self.parent
        while parent:
            level += 1
            parent = parent.parent
        return level

    def get_descendants(self):
        """Get all descendant accounts recursively"""
        descendants = list(self.children.all())
        for child in self.children.all():
            descendants.extend(child.get_descendants())
        return descendants

    @property
    def has_children(self):
        """Check if account has child accounts"""
        return self.children.exists()
    
    def can_be_deleted(self):
        """Check if account can be safely deleted"""
        # Cannot delete if has children
        if self.has_children:
            return False, "Cannot delete account with child accounts"
        
        # Cannot delete if it's a mother account with synced child COA accounts
        if self.child_coa_accounts.exists():
            return False, "Cannot delete mother account that has synced child COA accounts"
        
        return True, "Account can be deleted"
    
    def sync_from_mother_coa(self, mother_account, entity_type, entity_content_type, entity_id, entity_name, entity_number):
        """Sync this account structure from a mother COA account"""
        config = self.get_config()
        
        # Validate sync depth
        if mother_account.get_level() >= config.sync_depth:
            return None
        
        # Generate reference ID
        reference_id = self.generate_reference_id(entity_type, entity_number)
        
        # Update fields from mother account
        self.name = mother_account.name
        self.account_type = mother_account.account_type
        self.normal_balance = mother_account.normal_balance
        self.description = mother_account.description
        self.is_header = mother_account.is_header
        self.mother_account = mother_account
        self.is_synced_from_mother = True
        self.coa_entity_type = entity_type
        self.coa_entity_content_type = entity_content_type
        self.coa_entity_id = entity_id
        self.coa_entity_name = entity_name
        self.reference_id = reference_id
        
        self.save()
        return self

class AccountTemplate(models.Model):
    """Pre-built account templates for different industries"""
    
    INDUSTRY_CHOICES = [
        ('CONSTRUCTION', 'Construction'),
        ('RETAIL', 'Retail'),
        ('SERVICE', 'Service'),
        ('MANUFACTURING', 'Manufacturing'),
        ('PROFESSIONAL', 'Professional Services'),
        ('GENERAL', 'General Business'),
    ]
    
    name = models.CharField(max_length=200)
    industry = models.CharField(max_length=50, choices=INDUSTRY_CHOICES)
    description = models.TextField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        ordering = ['industry', 'name']
    
    def __str__(self):
        return f"Account Template - ID: {self.id} - {self.name} for {self.industry}"
    
    def apply_to_company(self, company):
        """Apply this template to a company"""
        # Get all template accounts
        template_accounts = self.template_accounts.filter(parent__isnull=True)
        
        for template_account in template_accounts:
            template_account.create_account_for_company(company)
        
        # Update company config with template info
        config, created = CompanyAccountingConfig.objects.get_or_create(
            company=company
        )
        config.industry_template = self.industry
        config.save()

class TemplateAccount(models.Model):
    """Individual accounts within a template"""

    template = models.ForeignKey(
        AccountTemplate,
        on_delete=models.CASCADE,
        related_name='template_accounts'
    )

    code = models.CharField(max_length=20)
    name = models.CharField(max_length=200)
    account_type = models.CharField(max_length=20, choices=Account.ACCOUNT_TYPES)
    parent = models.ForeignKey(
        'self',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='children'
    )
    description = models.TextField(blank=True)
    is_header = models.BooleanField(default=False)
    sort_order = models.IntegerField(default=0)
    
    class Meta:
        ordering = ['template', 'sort_order', 'code']
        unique_together = [['template', 'code']]
    
    def __str__(self):
        return f"Template Account - ID: {self.id} - Code: {self.code} - Name: {self.name} in Template: {self.template.name}"
    
    # Standard double-entry mapping: assets/expenses increase on debit; liabilities/equity/revenue on credit
    _NORMAL_BALANCE_MAP = {
        'ASSET': 'DEBIT',
        'EXPENSE': 'DEBIT',
        'LIABILITY': 'CREDIT',
        'EQUITY': 'CREDIT',
        'REVENUE': 'CREDIT',
    }

    def create_account_for_company(self, company, parent_account=None):
        """Create actual account from this template for a company"""
        normal_balance = self._NORMAL_BALANCE_MAP.get(self.account_type, 'DEBIT')
        account = Account.objects.create(
            company=company,
            name=self.name,
            account_type=self.account_type,
            normal_balance=normal_balance,
            description=self.description,
            is_header=self.is_header,
            parent=parent_account,
            created_by_user_type='CLI',
            created_by_user_display_name='System Template Importer',
            updated_by_user_type='CLI',
            updated_by_user_display_name='System Template Importer'
        )
        
        # Recursively create children
        for child_template in self.children.all():
            child_template.create_account_for_company(company, parent_account=account)
        
        return account


class Journal(models.Model):
    CATEGORY_CHOICES = [
        ('GENERAL', 'General'),
        ('SALES', 'Sales'),
        ('PURCHASE', 'Purchase'),
        ('CASH', 'Cash'),
        ('BANK', 'Bank'),
        ('PAYROLL', 'Payroll'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='journals')

    # Code + name
    code = models.CharField(max_length=10, unique=True, blank=True, null=True)
    name = models.CharField(max_length=100)

    # Behavior
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default='GENERAL')
    allow_manual = models.BooleanField(default=True)

    # Fields = float,int,list,string
    required_fields = models.JSONField(default=dict,null=True,blank=True) # Schema: {"Balance": "int", "Menu": "list", "Menu_Options": ["opt1", "opt2"]}
    required_fields_values = models.JSONField(default=dict, null=True, blank=True) # Actual values: {"Balance": 4000, "Menu": "opt1", "Menu_Options": "opt2"}

    # Numbering
    sequence_prefix = models.CharField(max_length=10, blank=True, null=True)

    # Currency
    default_currency = models.ForeignKey(Currency, on_delete=models.PROTECT)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=['company', 'code']),
            models.Index(fields=['company', 'category']),
            models.Index(fields=['company', 'name']),
        ]
        verbose_name = 'Journal'
        verbose_name_plural = 'Journals'

    def __str__(self):
        return f"Journal- {self.code} - {self.name} | Company: {self.company.company_name} | Category: {self.category}"

    # ---- auto code/prefix helpers ----
    def _suggest_code(self) -> str:
        parts = re.findall(r"[A-Za-z0-9]+", (self.name or "").upper())
        if not parts:
            base = "JRNL"
        elif len(parts) == 1:
            base = parts[0][:4]
        else:
            base = "".join(p[0] for p in parts)[:4] or parts[0][:3]
        base = base[:8]  # safety
        candidate, i = base, 1
        while Journal.objects.filter(code=candidate).exclude(pk=self.pk).exists():
            candidate = f"{base[:7]}{i}"
            i += 1
        return candidate

    def _auto_prefix(self) -> str:
        txt = re.sub(r"[^A-Za-z0-9]", "", (self.name or "").upper())
        if len(txt) < 3: txt = (txt + "XXX")[:3]
        return txt[:3]

    def save(self, *args, **kwargs):
        # prefix
        if not self.sequence_prefix:
            self.sequence_prefix = self._auto_prefix()
        # code
        if not self.code:
            with transaction.atomic():
                self.code = self._suggest_code()
        super().save(*args, **kwargs)
        # ensure sequence row
        JournalSequence.objects.get_or_create(journal=self)


class JournalSequence(models.Model):
    RESET_CHOICES = [('MONTH', 'Monthly'), ('NEVER', 'Never')]

    journal = models.OneToOneField(Journal, on_delete=models.CASCADE, related_name='sequence')
    reset = models.CharField(max_length=10, choices=RESET_CHOICES, default='MONTH')
    current_no = models.PositiveIntegerField(default=0)
    # Legacy column name; the value is now the YYMM voucher-date key last issued (e.g. 2609).
    last_reset_year = models.PositiveIntegerField(default=0, verbose_name='Last reset month (YYMM)')

    def __str__(self):
        return f"Seq {self.journal.code}: {self.current_no}"

    @classmethod
    def period_key(cls, voucher_date=None) -> int:
        """
        Return the YYMM numbering bucket for a voucher date — ``JournalEntry.date``, the date
        the voucher hits the ledger. Defaults to today; a datetime is read in local time.
        """
        if voucher_date is None:
            voucher_date = timezone.localdate()
        elif isinstance(voucher_date, str):
            try:
                voucher_date = date.fromisoformat(voucher_date[:10])
            except ValueError:
                raise ValidationError(f"Invalid voucher date '{voucher_date}' for numbering.")
        elif isinstance(voucher_date, datetime):
            if timezone.is_aware(voucher_date):
                voucher_date = timezone.localtime(voucher_date)
            voucher_date = voucher_date.date()
        if not isinstance(voucher_date, date):
            raise ValidationError("A voucher date is required for numbering.")
        return int(voucher_date.strftime('%y%m'))

    @classmethod
    def max_issued_number(cls, journal: Journal, period_key: int) -> int:
        prefix = f"{journal.sequence_prefix}-{period_key:04d}-"
        numbers = (
            int(suffix) for doc_no in
            JournalEntry.objects.filter(company=journal.company, doc_no__startswith=prefix)
            .values_list('doc_no', flat=True)
            if (suffix := doc_no[len(prefix):]).isdigit()
        )
        return max(numbers, default=0)

    @classmethod
    def next_doc_no(cls, journal: Journal, voucher_date=None) -> str:
        """
        Issue the next number in the month of the voucher date (``JournalEntry.date``), so a
        backdated voucher is numbered in the month it posts to. ``created_at`` is never used:
        it stays the audit record of when the voucher was keyed in.
        Existing monthly numbers set the high-water mark when the bucket changes.
        """
        from django.db import transaction
        period_key = cls.period_key(voucher_date)
        stem = f"{journal.sequence_prefix}-{period_key:04d}-"
        with transaction.atomic():
            # get_or_create so a journal whose sequence row is somehow missing doesn't raise;
            # re-fetch with select_for_update to serialize concurrent number issuance.
            cls.objects.get_or_create(journal=journal)
            seq = cls.objects.select_for_update().get(journal=journal)
            # Accept legacy YEAR rows until the MONTH migration has run.
            if seq.reset in ('MONTH', 'YEAR') and seq.last_reset_year != period_key:
                seq.current_no = 0
                seq.last_reset_year = period_key
            # A late import or administrator correction may have added a larger
            # monthly number since this sequence row was last used.
            seq.current_no = max(seq.current_no, cls.max_issued_number(journal, period_key))
            seq.current_no += 1
            while JournalEntry.objects.filter(
                company=journal.company,
                doc_no=f"{stem}{seq.current_no:04d}",
            ).exists():
                seq.current_no += 1
            seq.save(update_fields=['current_no', 'last_reset_year'])
            return f"{stem}{seq.current_no:04d}"

class JournalEntry(models.Model):
    
    STATUS = [
        ('DRAFT','Draft'), 
        ('RESUBMITTED','Resubmitted'),
        ('SUBMITTED','Submitted'),
        ('POSTED','Posted'), 
        ('REVERSED','Reversed'),
        ('ARCHIVED','Archived')
    ]
    
    USER_TYPE_CHOICES = (
        ('DJANGO_AUTH', 'Django Auth User'),
        ('HRM_USER', 'HRM User'),
    )
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company=models.ForeignKey(CompanyModelSnapShot,on_delete=models.PROTECT,related_name='journal_entries')
    journal = models.ForeignKey(Journal, on_delete=models.PROTECT, related_name='entries')
    
    # Date & period
    date = models.DateField()
    period = models.ForeignKey(FiscalPeriod, on_delete=models.PROTECT)
    
    # Numbering & status
    doc_no = models.CharField(max_length=30, blank=True, null=True)
    status = models.CharField(max_length=15, choices=STATUS, default='DRAFT')
    reference = models.CharField(max_length=255, blank=True, null=True)
    narration = models.TextField(blank=True, null=True)
    
    # Currency
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT)

    # External Integration with different model
    external_model_content_type=models.ForeignKey(ContentType,on_delete=models.DO_NOTHING,related_name='external_integration',help_text='Content type of the External model',null=True,blank=True)
    external_id = models.CharField(max_length=120, blank=True, null=True, unique=True)
    external_object=GenericForeignKey('external_model_content_type','external_id')
    external_object_display=models.TextField(null=True,blank=True)
    
    # Reversal Information
    reversal_of = models.ForeignKey('self', null=True, blank=True, on_delete=models.SET_NULL, related_name='reversals')
    
    # ---- COA context (must match Accounts used on lines) ----
    # MOTHER COA -> all blank; entity COA -> fill these 4 fields
    coa_entity_type = models.CharField(max_length=20,null=True, blank=True, default='')
    coa_entity_id = models.CharField(max_length=255,null=True, blank=True, default='')
    coa_entity_name = models.CharField(max_length=255,null=True, blank=True, default='')
    reference_id = models.CharField(max_length=20,null=True, blank=True, default='')

    # field to track resubmit
    can_resubmit = models.BooleanField(default=False)

    # System-generated origin marker (e.g. auto-created from a GRN approval).
    # The origin document itself is identified by external_model_content_type/external_id.
    is_system_generated = models.BooleanField(
        default=False,
        help_text='True when this voucher was auto-created by the system (e.g. from a GRN approval) rather than entered manually.'
    )
    system_source = models.CharField(
        max_length=30, blank=True, null=True, default='',
        help_text="Short code of the automated source that created this voucher, e.g. 'GRN', 'VENDOR_BILL', 'PAYMENT'."
    )

    created_at = models.DateTimeField(auto_now_add=True)
        
    class Meta:
        verbose_name="Voucher"
        verbose_name_plural="Vouchers"
        
        indexes=[
            models.Index(fields=['company', 'journal', 'date']),
            models.Index(fields=['company', 'doc_no']),
            models.Index(fields=['company', 'external_id']),
            models.Index(fields=['company', 'coa_entity_type', 'coa_entity_id']),
            # Every balance in the reporting subsystem filters company + status + date before
            # aggregating (accounting.reports.base.gl.GLQuery). Without this the trial balance
            # scans the whole voucher table once per opening/movement query.
            models.Index(fields=['company', 'status', 'date'], name='je_company_status_date_idx'),
            # The voucher list opens newest-created first; without this every page and
            # its COUNT sorted the company's whole voucher set.
            models.Index(fields=['company', '-created_at'], name='je_company_created_at_idx'),
        ]
        ordering=['-date','-doc_no']
    
    def __str__(self):
        return f"Journal Entry: {self.doc_no} | Status: {self.status} | of {self.company.company_name}"
    
    def is_mother_coa(self) -> bool:
        return not self.coa_entity_type and not self.coa_entity_id and not self.reference_id

class JournalEntryDraftUpdateInfo(models.Model):
    
    USER_TYPE_CHOICES = (
        ('DJANGO_AUTH', 'Django Auth User'),
        ('HRM_USER', 'HRM User'),
    )
    journal_entry=models.ForeignKey(JournalEntry,on_delete=models.CASCADE,null=False,blank=False)
    # Audit
    drafted_by_user_type=models.CharField(
        max_length=20,
        choices=USER_TYPE_CHOICES,
        help_text="Type of user who submitted the Journal"
    )
    drafted_by_user_content_type=models.ForeignKey(
        ContentType,on_delete=models.DO_NOTHING,
        related_name='journal_darfted_by',help_text="Content type of the User model"
    )
    drafted_by_user_id=models.CharField(
        max_length=255,help_text="ID of the Drafter"
    )
    drafted_by=GenericForeignKey('drafted_by_user_content_type','drafted_by_user_id')
    drafted_by_user_display_name=models.CharField(
        max_length=255,help_text="Display name of the user who Drafted"
    )
    
    last_drafted_at=models.DateTimeField(null=False,blank=False,auto_now_add=True)
    
    class Meta:
        verbose_name="Journal Entry Draft Updated By Record"
        verbose_name_plural="Journal Entry Draft Updated By Records"
    
    def __str__(self):
        return f"Journal Entry: {self.journal_entry} draft updated by: {self.drafted_by_user_display_name} | User type: {self.drafted_by_user_type}" 


class JournalEntrySubmittedBy(models.Model):
    USER_TYPE_CHOICES = (
        ('DJANGO_AUTH', 'Django Auth User'),
        ('HRM_USER', 'HRM User'),
    )
    
    journal_entry=models.ForeignKey(JournalEntry,on_delete=models.CASCADE,null=False,blank=False)
    
    # Submitted by info
    submitted_by_user_type=models.CharField(
        max_length=20,
        choices=USER_TYPE_CHOICES,
        help_text="Type of user who submitted the Journal"
    )
    submitted_by_user_content_type=models.ForeignKey(
        ContentType,on_delete=models.DO_NOTHING,
        related_name='journal_submitted_by',help_text="Content type of the User model"
    )
    submitted_by_user_id=models.CharField(
        max_length=255,help_text="ID of the Poster"
    )
    submitted_by=GenericForeignKey('submitted_by_user_content_type','submitted_by_user_id')
    submitted_by_user_display_name=models.CharField(
        max_length=255,help_text="Display name of the user who posted"
    )
    
    submitted_at=models.DateTimeField(null=False,blank=False,auto_now_add=True)
    
    class Meta:
        verbose_name="Journal Entry Submitted By Record"
        verbose_name_plural="Journal Entry Submitted By Records"
    
    def __str__(self):
        return f"Journal Entry: {self.journal_entry} submitted by: {self.submitted_by_user_display_name} | User type: {self.submitted_by_user_type}" 


class JournalLine(models.Model):
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    entry=models.ForeignKey(JournalEntry,on_delete=models.CASCADE,related_name='lines')
    line_no=models.PositiveIntegerField()
    
    account=models.ForeignKey(Account,on_delete=models.PROTECT,related_name='journal_line')
    
    # Subsidiary Ledger Tags
    subsidiary_entity = models.ForeignKey(
        SubsidiaryEntity,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="journal_lines"
    )
    # Subsidiary history snapshot
    subsidiary_entity_type = models.CharField(max_length=20, blank=True, null=True,default="")
    subsidiary_code = models.CharField(max_length=50, blank=True, null=True,default="")
    subsidiary_name = models.CharField(max_length=255, blank=True, null=True, default="")
        
    # Analysis tags
    cost_center=models.ForeignKey(CostCenter,null=False,blank=False,on_delete=models.PROTECT)

    description=models.TextField(null=True,blank=True)
    
    # Amounts in base currency (company currency) for the TB/GL
    debit = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)
    credit = models.DecimalField(max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES, default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        verbose_name="Journal Line"
        verbose_name_plural="Journal Lines"

        unique_together=[
            ('entry','line_no')
        ]
        indexes=[
            models.Index(fields=['entry', 'line_no']),
            models.Index(fields=['account']),
            models.Index(fields=['cost_center']),
            # The trial balance and every statement group by account over a date-filtered join
            # to the voucher. A lone `account` index still forces a row lookup per line to reach
            # `entry`; this one covers the join key too.
            models.Index(fields=['account', 'entry'], name='jl_account_entry_idx'),
        ]
        ordering = ['line_no']
    
    def __str__(self):
        return f"{self.line_no}: {self.account.code} Dr{self.debit} Cr{self.credit} | Cost center: {self.cost_center.cost_center_name}"

    # Basic intrinsic validations (service will still enforce stronger rules)
    def clean(self):
        # no line can be both debit and credit
        if (self.debit and self.credit) and (self.debit > 0 and self.credit > 0):
            raise ValidationError("A line cannot have both debit and credit > 0.")

        # COA context consistency: the account must belong to same COA as entry
        e = self.entry
        a = self.account
        if e.is_mother_coa():
            # entry uses mother COA, account must be mother COA
            if a.coa_entity_type or a.coa_entity_id or a.reference_id:
                raise ValidationError("Mother-COA entry cannot use an entity COA account.")
        else:
            # entry uses entity COA, account must match the same entity context
            if (a.coa_entity_type != e.coa_entity_type or
                a.coa_entity_id != e.coa_entity_id or
                a.reference_id != e.reference_id):
                raise ValidationError("Entry COA context and Account COA context must match.")
        
        policy=AccountSubLedgerPolicy.objects.filter(
            company=e.company,
            account=a,
            is_active=True
        ).first()
        
        if not policy:
            return
        if policy.strictness == SubLedgerStrictness.REQUIRED:
            if not self.subsidiary_entity:
                raise ValidationError("This account requires a subsidiary entity (subledger tag).")

        if self.subsidiary_entity:
            # Must match company and allowed types
            policy.validate_entity(self.subsidiary_entity)

            if not self.subsidiary_entity.is_active:
                raise ValidationError("Selected subsidiary entity is inactive.")
            
    def save(self,*args, **kwargs):
        # Find lines for the journal by line no in descending order
        if self._state.adding:
            last_line_no = JournalLine.objects.filter(
                entry=self.entry
            ).values('line_no').order_by('-line_no').first()

            if last_line_no:
                self.line_no = last_line_no['line_no'] + 1
            else:
                self.line_no = 1
        if self.subsidiary_entity:
            self.subsidiary_entity_type = self.subsidiary_entity.entity_type
            self.subsidiary_code = self.subsidiary_entity.code or ""
            self.subsidiary_name = self.subsidiary_entity.display_name or ""
        super().save(*args, **kwargs)

    @classmethod
    def renumber(cls, entry):
        """
        Close the gaps deleted lines left, keeping the order: 1, 2, 3, ...

        One row at a time, lowest first, so each line moves into a number already freed.
        A bulk ``line_no - 1`` is checked against the unique (entry, line_no) row by row in
        the order Postgres stores the rows, and a line edited earlier is stored last — so
        line 3 could move onto 2 before 2 had moved.
        """
        lines = cls.objects.filter(entry=entry).order_by('line_no').values_list('pk', 'line_no')
        for number, (pk, line_no) in enumerate(list(lines), start=1):
            if line_no != number:
                cls.objects.filter(pk=pk).update(line_no=number)
