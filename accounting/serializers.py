from rest_framework import serializers
from .models import (
    Currency, FxRate, FiscalYear, FiscalPeriod,
    CompanyAccountingConfig, Account, AccountTemplate, TemplateAccount
)
from django.db import transaction
from django.utils import timezone
import logging
logger=logging.getLogger(__name__)

class CurrencyListSerializer(serializers.ModelSerializer):
    """Serializer for Currency model to fetch Current List"""
    
    class Meta:
        model = Currency
        fields = ['id','company','code', 'name', 'symbol', 'precision']
        read_only_fields = ['id']

class CurrencySerializer(serializers.ModelSerializer):
    """Serializer for Currency model"""
    
    class Meta:
        model = Currency
        fields = ['id','company','code', 'name', 'symbol', 'precision']
        read_only_fields = ['id']
    
    def validate_code(self, value):
        """Ensure currency code is uppercase"""
        return value.upper()
    
    def validate_company(self, value):
        """Validate unique currency code within company"""
        """Ensure company is provided and exists"""
        if not value:
            raise serializers.ValidationError("Company is required")
        return value
    
    def validate(self, attrs):
        '''Validate unique currency code within company'''
        
        company = attrs.get('company') or self.instance.company
        code = attrs.get('code') or self.instance.code
        
        if Currency.objects.filter(company=company, code=code).exclude(id=getattr(self.instance, 'id', None)).exists():
            raise serializers.ValidationError(
                f"Currency with code '{code}' already exists for this company."
            )
        return attrs

class FxRateSerializer(serializers.ModelSerializer):
    """Serializer for Foreign Exchange Rate"""
    from_currency_code = serializers.CharField(source='from_currency.code', read_only=True)
    to_currency_code = serializers.CharField(source='to_currency.code', read_only=True)
    
    class Meta:
        model = FxRate
        fields = [
            'id', 'from_currency', 'to_currency', 'from_currency_code',
            'to_currency_code', 'rate', 'date', 'company'
        ]
        read_only_fields = ['id', 'company']  # Make company read-only to prevent changes
    
    def validate(self, attrs):
        """Enhanced validation for FX Rate"""
        # Get currencies from attrs or from existing instance
        from_currency = attrs.get('from_currency', getattr(self.instance, 'from_currency', None))
        to_currency = attrs.get('to_currency', getattr(self.instance, 'to_currency', None))
        
        # Skip validation if currencies are not available (shouldn't happen in normal flow)
        if not from_currency or not to_currency:
            logger.warning("Currencies not available for validation")
            return attrs
        
        # 1. Ensure from_currency and to_currency are different
        if from_currency.id == to_currency.id:
            raise serializers.ValidationError(
                "From currency and to currency must be different"
            )
        
        # 2. Ensure both currencies belong to the same company
        if from_currency.company_id != to_currency.company_id:
            raise serializers.ValidationError(
                "Both currencies must belong to the same company"
            )
        
        # 3. Auto-set company from currencies (only for create)
        if not self.instance and 'company' not in attrs:
            attrs['company'] = from_currency.company
        
        logger.info(f"✓ Validation passed - From: {from_currency.code}, To: {to_currency.code}")
        return attrs
    
    def validate_from_currency(self, value):
        """Prevent changing from_currency on update"""
        if self.instance and self.instance.from_currency != value:
            raise serializers.ValidationError(
                "Cannot change from_currency on existing FxRate. Create a new record instead."
            )
        return value
    
    def validate_to_currency(self, value):
        """Prevent changing to_currency on update"""
        if self.instance and self.instance.to_currency != value:
            raise serializers.ValidationError(
                "Cannot change to_currency on existing FxRate. Create a new record instead."
            )
        return value

class FiscalPeriodSerializer(serializers.ModelSerializer):
    """Serializer for Fiscal Period"""
    
    class Meta:
        model = FiscalPeriod
        fields = [
            'id', 'fiscal_year', 'name', 'start_date', 
            'end_date', 'status'
        ]
        read_only_fields = ['id']
    
    def validate(self, attrs):
        """Validate date ranges"""
        if attrs.get('start_date') and attrs.get('end_date'):
            if attrs['start_date'] >= attrs['end_date']:
                raise serializers.ValidationError(
                    "Start date must be before end date"
                )
        return attrs

class FiscalYearSerializer(serializers.ModelSerializer):
    """Serializer for Fiscal Year with nested periods"""
    fiscal_periods = FiscalPeriodSerializer(many=True, read_only=True)
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    
    class Meta:
        model = FiscalYear
        fields = [
            'id', 'company', 'company_name', 'start_date', 
            'end_date', 'is_active', 'is_closed', 'fiscal_periods'
        ]
        read_only_fields = ['id']
    
    def validate(self, attrs):
        """Validate fiscal year"""
        if attrs.get('start_date') and attrs.get('end_date'):
            if attrs['start_date'] >= attrs['end_date']:
                raise serializers.ValidationError(
                    "Start date must be before end date"
                )
        
        # Prevent closing active fiscal year
        if attrs.get('is_closed') and attrs.get('is_active'):
            raise serializers.ValidationError(
                "Cannot set fiscal year as both active and closed"
            )
        
        return attrs
class CompanyAccountingConfigCreateUpdateSerializer(serializers.ModelSerializer):
    """Serializer for creating/updating Company Accounting Configuration"""
    
    class Meta:
        model = CompanyAccountingConfig
        fields = [
            'company', 'coa_type', 'coa_entity_type', 'sync_depth',
            'code_format', 'spacing_strategy', 'max_hierarchy_depth',
            'allow_transactions_on_header', 'enforce_parent_type_match',
            'fiscal_year_start_month', 'fiscal_year_start_day',
            'currency', 'enable_multi_currency', 'industry_template'
        ]
    
    def validate(self, attrs):
        """Custom validation"""
        # Call model's clean method for validation
        instance = CompanyAccountingConfig(**attrs)
        if self.instance:
            # Update mode
            exisiting_coa = CompanyAccountingConfig.objects.filter(company=attrs.get('company')).first()
            if exisiting_coa.coa_type == 'MULTIPLE' and attrs.get('coa_type') == 'SINGLE':
                exisiting_accounts_counts = Account.objects.filter(company=attrs.get('company')).count()
                if exisiting_accounts_counts > 0:
                    raise serializers.ValidationError(f"There are {exisiting_accounts_counts} exisiting accounts.\
                                                      Delete them first to switch")
                
            for key, value in attrs.items():
                setattr(instance, key, value)
        
        try:
            instance.clean()
        except Exception as e:
            raise serializers.ValidationError(str(e))
        
        return attrs
class CompanyAccountingConfigSerializer(serializers.ModelSerializer):
    """Serializer for Company Accounting Configuration"""
    currency_code = serializers.CharField(source='currency.code', read_only=True)
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    get_spacicing_strategy_display=serializers.SerializerMethodField()
    coa_entity_type_display = serializers.SerializerMethodField()
    
    class Meta:
        model = CompanyAccountingConfig
        fields = [
            'pk','company', 'company_name', 'code_format', 'spacing_strategy','get_spacicing_strategy_display',
            'max_hierarchy_depth', 'allow_transactions_on_header','coa_type','sync_depth','coa_entity_type','coa_entity_type_display',
            'enforce_parent_type_match', 'fiscal_year_start_month',
            'fiscal_year_start_day', 'currency', 'currency_code',
            'enable_multi_currency', 'industry_template',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at']
    
    def get_coa_entity_type_display(self,obj):
        return obj.get_coa_entity_type_display()
    
    def get_get_spacicing_strategy_display(self,obj):
        return obj.get_spacing_strategy_display()
    
    def validate_currency(self, value):
        """Validate currency belongs to the company"""
        # Get company from initial data or instance
        company_id = self.initial_data.get('company')
        if not company_id and self.instance:
            company_id = self.instance.company_id
        
        if value and company_id:
            if str(value.company_id) != str(company_id):
                raise serializers.ValidationError(
                    f"Currency must belong to the same company. "
                    f"This currency belongs to '{value.company.company_name}'."
                )
        
        return value
    
    def validate(self, attrs):
        """Additional validation if needed"""
        currency = attrs.get('currency')
        company = attrs.get('company')
        
        # For updates, get company from instance if not in attrs
        if not company and self.instance:
            company = self.instance.company
        
        if currency and company:
            if currency.company != company:
                raise serializers.ValidationError({
                    'currency': f"Currency must belong to company '{company.company_name}'."
                })
        
        return attrs

class AccountListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for account lists"""
    parent_code = serializers.CharField(source='parent.code', read_only=True)
    parent_name = serializers.CharField(source='parent.name', read_only=True)
    full_path = serializers.CharField(read_only=True)
    level = serializers.SerializerMethodField()

    class Meta:
        model = Account
        fields = [
            'id', 'code', 'name', 'account_type','coa_entity_type','coa_entity_id',
            'coa_entity_name','parent',
            'description','parent_code', 'parent_name', 'is_active', 'is_header',
            'full_path', 'level','normal_balance'
        ]

    def get_level(self, obj):
        parents = self._company_parent_map(obj)
        if parents is None:
            return obj.get_level()
        # Same count Account.get_level walks, read from one id -> parent_id map
        # instead of one query per ancestor per row.
        level, parent_id, seen = 0, obj.parent_id, set()
        while parent_id and parent_id not in seen:
            seen.add(parent_id)
            level += 1
            parent_id = parents.get(parent_id)
        return level

    def _company_parent_map(self, obj):
        if not isinstance(getattr(self, 'parent', None), serializers.ListSerializer):
            return None
        maps = getattr(self, '_parent_maps', None)
        if maps is None:
            maps = self._parent_maps = {}
        if obj.company_id not in maps:
            maps[obj.company_id] = dict(
                Account.objects.filter(company_id=obj.company_id).values_list('id', 'parent_id')
            )
        return maps[obj.company_id]

class AccountTreeNodeSerializer(serializers.ModelSerializer):
    """
    Lightweight serializer for lazy tree loading.

    Deliberately avoids ``get_level`` / ``get_full_path`` (which walk the parent
    chain and cause N+1 queries). ``has_children`` is read from a queryset
    annotation (Exists subquery), so a whole level serializes in a single query.
    ``is_match`` is only populated by the search endpoint.
    """
    parent_name = serializers.CharField(source='parent.name', read_only=True)
    # `child_exists` is a queryset annotation (the model's own `has_children`
    # property would trigger a query per row, so we don't use it here).
    has_children = serializers.BooleanField(source='child_exists', read_only=True)
    is_match = serializers.SerializerMethodField()

    class Meta:
        model = Account
        fields = [
            'id', 'code', 'name', 'account_type', 'normal_balance',
            'parent', 'parent_name', 'coa_entity_type', 'coa_entity_id',
            'coa_entity_name', 'reference_id', 'description',
            'is_active', 'is_header', 'has_children', 'is_match'
        ]

    def get_is_match(self, obj):
        # Only the search endpoint sets this on the instance; defaults to False.
        return bool(getattr(obj, 'is_match', False))

class AccountDetailSerializer(serializers.ModelSerializer):
    """Detailed serializer for account with all relations"""
    parent_details = AccountListSerializer(source='parent', read_only=True)
    children = AccountListSerializer(many=True, read_only=True)
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    full_path = serializers.CharField(read_only=True)
    level = serializers.IntegerField(source='get_level', read_only=True)
    can_delete = serializers.SerializerMethodField()
    
    class Meta:
        model = Account
        fields = [
            'id', 'company', 'company_name', 'code', 'name', 
            'account_type','normal_balance', 'parent', 'parent_details', 'children',
            'description', 'is_active', 'is_header', 'full_path',
            'level', 'can_delete', 'created_at', 'updated_at',
            'created_by_user_type', 'created_by_user_display_name',
            'updated_by_user_type', 'updated_by_user_display_name'
        ]
        read_only_fields = [
            'id', 'company', 'created_at', 'updated_at',
            'created_by_user_type', 'created_by_user_display_name',
            'updated_by_user_type', 'updated_by_user_display_name'
        ]
    
    def get_can_delete(self, obj):
        """Check if account can be deleted"""
        can_delete, message = obj.can_be_deleted()
        return {'allowed': can_delete, 'message': message}
    
class AccountCreateUpdateSerializer(serializers.ModelSerializer):
    """Serializer for creating/updating accounts"""
    
    class Meta:
        model = Account
        fields = [
            'code', 'name', 'account_type', 'parent', 'normal_balance',
            'description', 'is_active', 'is_header',
            'coa_entity_type', 'coa_entity_content_type', 'coa_entity_id',
            'coa_entity_name', 'reference_id', 'mother_account',
            'is_synced_from_mother'
        ]
        extra_kwargs = {
            'code': {'required': False},
            'coa_entity_content_type': {'required': False},
            'coa_entity_id': {'required': False},
            'coa_entity_name': {'required': False},
            'reference_id': {'required': False},
        }
    
    def validate(self, attrs):
        """Custom validation"""
        # Get company from context
        company = self.context.get('company')
        if not company:
            raise serializers.ValidationError("Company context is required")
        
        if self.instance and 'account_type' in attrs:
            if attrs['account_type'] != self.instance.account_type:
                raise serializers.ValidationError({
                    'account_type': "Account type cannot be changed once created."
                })
        
        # If parent is provided, ensure it belongs to same company
        parent = attrs.get('parent')
        if parent and parent.company != company:
            raise serializers.ValidationError(
                "Parent account must belong to the same company"
            )
        
        # Get config
        config = CompanyAccountingConfig.objects.filter(company=company).first()
        if not config:
            raise serializers.ValidationError(
                "Accounting configuration not found for this company"
            )
        
        # Validate COA type settings
        coa_entity_type = attrs.get('coa_entity_type', '')
        
        if config.coa_type == 'SINGLE':
            if coa_entity_type:
                raise serializers.ValidationError(
                    "COA entity type should not be set for Single COA setup"
                )
        elif config.coa_type == 'MULTIPLE':
            if coa_entity_type and coa_entity_type != config.coa_entity_type:
                raise serializers.ValidationError(
                    f"COA entity type must be {config.coa_entity_type} as per company configuration"
                )
        
        # Validate parent account type matching (if enforced)
        if parent and config.enforce_parent_type_match:
            if parent.account_type != attrs.get('account_type'):
                raise serializers.ValidationError(
                    "Account type must match parent account type"
                )
        
        # Ensure parent belongs to same COA
        if parent:
            if parent.coa_entity_type != coa_entity_type:
                raise serializers.ValidationError(
                    "Parent account must belong to the same COA entity"
                )
            
            parent_entity_id = attrs.get('coa_entity_id', '')
            if parent.coa_entity_id != parent_entity_id:
                raise serializers.ValidationError(
                    "Parent account must belong to the same COA entity instance"
                )
            
        code = attrs.get('code')
        if code:
            existing = Account.objects.filter(
                company=company, 
                code=code
            ).exclude(id=self.instance.id if self.instance else None)
            
            if existing.exists():
                raise serializers.ValidationError({
                    'code': f"Account with code '{code}' already exists for this company."
                })
        
        return attrs


class TemplateAccountSerializer(serializers.ModelSerializer):
    """Serializer for Template Account"""
    children = serializers.SerializerMethodField()
    
    class Meta:
        model = TemplateAccount
        fields = [
            'id', 'template', 'code', 'name', 'account_type',
            'parent', 'description', 'is_header', 'sort_order', 'children'
        ]
        read_only_fields = ['id']
    
    def get_children(self, obj):
        """Get nested children recursively"""
        children = obj.children.all()
        return TemplateAccountSerializer(children, many=True).data


class AccountTemplateSerializer(serializers.ModelSerializer):
    """Serializer for Account Template"""
    template_accounts = TemplateAccountSerializer(many=True, read_only=True)
    industry_display = serializers.CharField(source='get_industry_display', read_only=True)
    account_count = serializers.SerializerMethodField()
    
    class Meta:
        model = AccountTemplate
        fields = [
            'id', 'name', 'industry', 'industry_display',
            'description', 'is_active', 'created_at',
            'template_accounts', 'account_count'
        ]
        read_only_fields = ['id', 'created_at']
    
    def get_account_count(self, obj):
        """Count template accounts"""
        return obj.template_accounts.count()


class AccountTemplateListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for template listing"""
    industry_display = serializers.CharField(source='get_industry_display', read_only=True)
    account_count = serializers.SerializerMethodField()
    
    class Meta:
        model = AccountTemplate
        fields = [
            'id', 'name', 'industry', 'industry_display',
            'description', 'is_active', 'account_count'
        ]
    
    def get_account_count(self, obj):
        return obj.template_accounts.count()


class ApplyTemplateSerializer(serializers.Serializer):
    """Serializer for template application validation"""
    template_id = serializers.IntegerField()
    overwrite_existing = serializers.BooleanField(default=False)
    
    def validate_template_id(self, value):
        """Validate template exists and is active"""
        try:
            template = AccountTemplate.objects.get(id=value, is_active=True)
        except AccountTemplate.DoesNotExist:
            raise serializers.ValidationError("Template not found or inactive")
        return value


class CloneAccountSerializer(serializers.Serializer):
    """Serializer for account cloning"""
    target_company_id = serializers.UUIDField()
    clone_children = serializers.BooleanField(default=True)
    
    def validate_target_company_id(self, value):
        """Validate target company exists"""
        from snapshot.models import CompanyModelSnapShot
        try:
            CompanyModelSnapShot.objects.get(id=value)
        except CompanyModelSnapShot.DoesNotExist:
            raise serializers.ValidationError("Target company not found")
        return value


class AccountHierarchySerializer(serializers.ModelSerializer):
    """Serializer for hierarchical account tree representation"""
    children = serializers.SerializerMethodField()
    
    class Meta:
        model = Account
        fields = ['id', 'code', 'name', 'account_type', 'is_header', 'children']
    
    def get_children(self, obj):
        """Recursively get children"""
        children = obj.children.filter(is_active=True)
        return AccountHierarchySerializer(children, many=True).data