from django.db import models
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey
from django.core.validators import MinValueValidator, MaxValueValidator, RegexValidator
from django.forms import ValidationError
from snapshot.models import CompanyModelSnapShot
import uuid
# Create your models here.

class Currency(models.Model):
    company=models.ForeignKey(CompanyModelSnapShot,on_delete=models.SET_NULL,related_name='currencies',null=True)
    code=models.CharField(max_length=10,help_text="BDT, USD, INR etc")
    name=models.CharField(max_length=50)
    symbol=models.CharField(max_length=10)
    precision=models.PositiveSmallIntegerField(default=2,help_text="Number of decimal places")
    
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
    rate=models.DecimalField(max_digits=20,decimal_places=6)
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
    
    def __str__(self):
        return f"Fiscal Year - ID: {self.id} - {self.start_date} to {self.end_date} for {self.company.company_name or 'Unknown'} -> Active: {self.is_active} Closed: {self.is_closed}"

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
    
    def __str__(self):
        return f"Fiscal Period - ID: {self.id} - {self.name} ({self.start_date} to {self.end_date}) Status: {self.status} for Fiscal Year ID: {self.fiscal_year.id}"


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
    
    company = models.OneToOneField(
        CompanyModelSnapShot,
        on_delete=models.CASCADE,
        related_name='accounting_config',
        primary_key=True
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
    
    currency=models.OneToOneField(Currency,on_delete=models.SET_NULL,null=True,related_name='company_configurations')
    
    enable_multi_currency = models.BooleanField(
        default=False,
        help_text='Enable multi-currency support'
    )
    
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
        return f"Company Accounting Config for {self.company.company_name or 'Unknown'}"
    
    def get_spacing_value(self, level):
        """Get intelligent spacing based on hierarchy level"""
        if self.spacing_strategy == 'INTELLIGENT':
            # Level 0 (root): 1000 spacing
            # Level 1: 100 spacing
            # Level 2+: 10 spacing
            spacing_map = {
                0: 1000,
                1: 100,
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
    """Chart of Accounts model with hierarchical structure"""
    
    USER_TYPE_CHOICES = (
        ('DJANGO_AUTH', 'Django Auth User'),
        ('HRM_USER', 'HRM User'),
        ('CLI', 'Command Line Interface'),
        ('BULK_IMPORT', 'Bulk Import Tool'),
    )
    
    ACCOUNT_TYPES = [
        ('ASSET', 'Asset'),
        ('LIABILITY', 'Liability'),
        ('EQUITY', 'Equity'),
        ('REVENUE', 'Revenue'),
        ('EXPENSE', 'Expense'),
    ]
    
    # Root account code starting points for each type
    ACCOUNT_TYPE_PREFIXES = {
        'ASSET': '1',
        'LIABILITY': '2',
        'EQUITY': '3',
        'REVENUE': '4',
        'EXPENSE': '5',
    }

    company = models.ForeignKey(
        CompanyModelSnapShot,
        on_delete=models.CASCADE,
        related_name='accounts'
    )
    
    code = models.CharField(
        max_length=20,
        blank=True,
        validators=[RegexValidator(
            regex=r'^[0-9]+$',
            message='Account code must contain only numbers'
        )],
        unique=True,
        help_text='Auto-generated hierarchical code. Leave blank for auto-generation.'
    )
    
    name = models.CharField(max_length=200)
    
    account_type = models.CharField(
        max_length=20,
        choices=ACCOUNT_TYPES
    )
    
    normal_balance=models.CharField(max_length=10,choices=[('DEBIT','Debit'), ('CREDIT','Credit'),('','')],default='')
    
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
    
    # Generic Foreign Key for the created_by_user (can be ERPUserModel or EmployeeModelSnapshot)
    created_by_user_type = models.CharField(
        max_length=20, 
        choices=USER_TYPE_CHOICES,
        help_text="Type of user who performed the action"
    )
    created_by_user_content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        related_name='account_created_by_users',
        help_text="Content type of the user model",null=True, blank=True
    )
    created_by_user_id = models.CharField(
        max_length=255,
        help_text="ID of the user who performed the action",null=True, blank=True
    )
    created_by_user = GenericForeignKey('created_by_user_content_type', 'created_by_user_id')
    
    # User display information (cached for performance and data integrity)
    created_by_user_display_name = models.CharField(
        max_length=255,
        help_text="Display name of user at time of action",null=True, blank=True
    )
    
    
    # Generic Foreign Key for the updated_by_user (can be ERPUserModel or EmployeeModelSnapshot)
    updated_by_user_type = models.CharField(
        max_length=20, 
        choices=USER_TYPE_CHOICES,
        help_text="Type of user who performed the action"
    )
    updated_by_user_content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        related_name='account_updated_by_users',
        help_text="Content type of the user model",null=True, blank=True
    )
    updated_by_user_id = models.CharField(
        max_length=255,
        help_text="ID of the user who performed the action",null=True, blank=True
    )
    updated_by_user = GenericForeignKey('updated_by_user_content_type', 'updated_by_user_id')
    
    # User display information (cached for performance and data integrity)
    updated_by_user_display_name = models.CharField(
        max_length=255,
        help_text="Display name of user at time of action",null=True, blank=True
    )

    class Meta:
        ordering = ['company', 'code']
        unique_together = [['company', 'code']]
        indexes = [
            models.Index(fields=['company', 'code']),
            models.Index(fields=['company', 'account_type']),
            models.Index(fields=['company', 'parent']),
        ]

    def __str__(self):
        return f"Account - ID: {self.id} - Code: {self.code} - Name: {self.name} - Path: {self.get_full_path()} - Normal Balance: {self.normal_balance} for {self.company.company_name or 'Unknown'}"
    
    def get_config(self):
        """Get company's accounting configuration"""
        config, created = CompanyAccountingConfig.objects.get_or_create(
            company=self.company
        )
        return config

    def generate_code(self):
        """Generate hierarchical account code automatically with intelligent spacing"""
        config = self.get_config()
        
        if self.parent:
            # Get current hierarchy level
            current_level = self.get_level()
            
            # Child account: find siblings and increment
            siblings = Account.objects.filter(
                company=self.company,
                parent=self.parent
            ).exclude(pk=self.pk).order_by('-code')
            
            parent_code = self.parent.code
            parent_code_int = int(parent_code)
            
            # Get spacing based on level
            spacing = config.get_spacing_value(current_level)
            
            if siblings.exists():
                last_sibling_code = siblings.first().code
                last_code_int = int(last_sibling_code)
                new_code_int = last_code_int + spacing
                new_code = str(new_code_int)
            else:
                # First child: use parent spacing
                parent_level = current_level - 1
                parent_spacing = config.get_spacing_value(parent_level)
                new_code_int = parent_code_int + (parent_spacing // 10)
                new_code = str(new_code_int)
            
            return new_code
        else:
            # Root account: use type prefix
            prefix = self.ACCOUNT_TYPE_PREFIXES.get(self.account_type, '9')
            spacing = config.get_spacing_value(0)
            
            # Find the last root account of this type for this company
            last_account = Account.objects.filter(
                company=self.company,
                account_type=self.account_type,
                parent__isnull=True
            ).exclude(pk=self.pk).order_by('-code').first()
            
            if last_account:
                try:
                    last_code = int(last_account.code)
                    new_code = str(last_code + spacing)
                except ValueError:
                    new_code = f"{prefix}000"
            else:
                # First account of this type
                new_code = f"{prefix}000"
            
            return new_code

    def clean(self):
        """Validate account data with configuration rules"""
        config = self.get_config()
        
        # Ensure parent account belongs to same company
        if self.parent and self.parent.company != self.company:
            raise ValidationError("Parent account must belong to the same company")
        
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
        
        # Validate hierarchical code structure if code is provided
        if self.code and self.parent and self.code != self.generate_code():
            # Check if child code is numerically greater than parent code
            try:
                parent_code_int = int(self.parent.code)
                child_code_int = int(self.code)
                
                # Child code must be greater than parent code for hierarchy
                if child_code_int <= parent_code_int:
                    raise ValidationError(
                        f"Child account code ({self.code}) must be greater than parent code ({self.parent.code})"
                    )
            except ValueError:
                # If codes aren't pure numbers, skip validation
                pass
        
        # Business rule: Header accounts validation
        if self.is_header and not config.allow_transactions_on_header:
            # This validation can be extended when transaction model is integrated
            pass

    def save(self, *args, **kwargs):
        # Auto-generate code if not provided
        if not self.code:
            self.code = self.generate_code()
        
        self.full_clean()
        super().save(*args, **kwargs)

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
        
        # Additional checks can be added here (e.g., has transactions)
        # if self.transactions.exists():
        #     return False, "Cannot delete account with transactions"
        
        return True, "Account can be deleted"
    
    def clone_to_company(self, target_company, clone_children=True):
        """Clone this account (and optionally its children) to another company"""
        # Create copy of this account
        cloned = Account.objects.create(
            company=target_company,
            name=self.name,
            account_type=self.account_type,
            description=self.description,
            is_header=self.is_header,
            parent=None  # Will be set if cloning hierarchy
        )
        
        # Clone children recursively
        if clone_children:
            for child in self.children.all():
                child_clone = child.clone_to_company(target_company, clone_children=True)
                child_clone.parent = cloned
                child_clone.save()
        
        return cloned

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
    
    def create_account_for_company(self, company, parent_account=None):
        """Create actual account from this template for a company"""
        # Create the account
        account = Account.objects.create(
            company=company,
            name=self.name,
            account_type=self.account_type,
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
