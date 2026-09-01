from rest_framework import serializers
from django.contrib.contenttypes.models import ContentType

from accounting.subsidiary_ledger_management.models import (
    SubsidiaryEntity, 
    SubsidiaryEntityType,
    AccountSubLedgerPolicy, 
    SubLedgerStrictness
)

class SubsidiaryEntityListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for listing subsidiary entities"""
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    entity_type_display = serializers.CharField(source='get_entity_type_display', read_only=True)
    
    class Meta:
        model = SubsidiaryEntity
        fields = [
            'id',
            'company',
            'company_name',
            'entity_type',
            'entity_type_display',
            'code',
            'display_name',
            'is_active',
            'created_at',
            'updated_at',
        ]

class SubsidiaryEntityDetailSerializer(serializers.ModelSerializer):
    """Detailed serializer for subsidiary entity with linked object info"""
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    entity_type_display = serializers.CharField(source='get_entity_type_display', read_only=True)
    content_type_name = serializers.SerializerMethodField()
    
    class Meta:
        model = SubsidiaryEntity
        fields = [
            'id',
            'company',
            'company_name',
            'entity_type',
            'entity_type_display',
            'content_type',
            'content_type_name',
            'object_id',
            'code',
            'display_name',
            'is_active',
            'created_at',
            'updated_at',
        ]
    
    def get_content_type_name(self, obj):
        if obj.content_type:
            return f"{obj.content_type.app_label}.{obj.content_type.model}"
        return None

class SubsidiaryEntityCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating subsidiary entity"""
    content_type_app_label = serializers.CharField(write_only=True)
    content_type_model = serializers.CharField(write_only=True)
    
    class Meta:
        model = SubsidiaryEntity
        fields = [
            'company',
            'entity_type',
            'content_type_app_label',
            'content_type_model',
            'object_id',
            'display_name',
            'is_active',
        ]
    
    def validate_entity_type(self, value):
        if value not in SubsidiaryEntityType.values:
            raise serializers.ValidationError(
                f"Invalid entity type. Must be one of: {', '.join(SubsidiaryEntityType.values)}"
            )
        return value
    
    def validate(self, attrs):
        # Get content type from app_label and model
        app_label = attrs.pop('content_type_app_label')
        model = attrs.pop('content_type_model')
        
        try:
            content_type = ContentType.objects.get(app_label=app_label, model=model)
        except ContentType.DoesNotExist:
            raise serializers.ValidationError({
                'content_type': f"Content type '{app_label}.{model}' does not exist."
            })
        
        attrs['content_type'] = content_type
        
        # Validate that the linked object exists
        model_class = content_type.model_class()
        object_id = attrs.get('object_id')
        
        if model_class and object_id:
            if not model_class.objects.filter(pk=object_id).exists():
                raise serializers.ValidationError({
                    'object_id': f"Object with ID '{object_id}' does not exist in {app_label}.{model}."
                })
        
        return attrs
    
    def create(self, validated_data):
        return SubsidiaryEntity.objects.create(**validated_data)

class SubsidiaryEntityUpdateSerializer(serializers.ModelSerializer):
    """Serializer for updating subsidiary entity (limited fields)"""
    
    class Meta:
        model = SubsidiaryEntity
        fields = [
            'entity_type',
            'display_name',
            'is_active',
        ]

class AccountSubLedgerPolicyListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for listing policies"""
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    account_code = serializers.CharField(source='account.code', read_only=True)
    account_name = serializers.CharField(source='account.name', read_only=True)
    strictness_display = serializers.CharField(source='get_strictness_display', read_only=True)
    allowed_types = serializers.SerializerMethodField()
    
    class Meta:
        model = AccountSubLedgerPolicy
        fields = [
            'id',
            'company',
            'company_name',
            'account',
            'account_code',
            'account_name',
            'strictness',
            'strictness_display',
            'allow_supplier',
            'allow_customer',
            'allow_employee',
            'allow_project',
            'allow_equipment',
            'allow_warehouse',
            'allowed_types',
            'is_active',
        ]

    def get_allowed_types(self, obj):
        return list(obj.allowed_types())

class AccountSubLedgerPolicyDetailSerializer(serializers.ModelSerializer):
    """Detailed serializer for policy"""
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    account_code = serializers.CharField(source='account.code', read_only=True)
    account_name = serializers.CharField(source='account.name', read_only=True)
    account_type = serializers.CharField(source='account.account_type', read_only=True)
    strictness_display = serializers.CharField(source='get_strictness_display', read_only=True)
    allowed_types = serializers.SerializerMethodField()
    
    class Meta:
        model = AccountSubLedgerPolicy
        fields = [
            'id',
            'company',
            'company_name',
            'account',
            'account_code',
            'account_name',
            'account_type',
            'strictness',
            'strictness_display',
            'allow_supplier',
            'allow_customer',
            'allow_employee',
            'allow_project',
            'allow_equipment',
            'allow_warehouse',
            'allowed_types',
            'is_active',
        ]

    def get_allowed_types(self, obj):
        return list(obj.allowed_types())

class AccountSubLedgerPolicyCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating policy"""

    class Meta:
        model = AccountSubLedgerPolicy
        fields = [
            'company',
            'account',
            'strictness',
            'allow_supplier',
            'allow_customer',
            'allow_employee',
            'allow_project',
            'allow_equipment',
            'allow_warehouse',
            'is_active',
        ]
    
    def validate_strictness(self, value):
        if value not in SubLedgerStrictness.values:
            raise serializers.ValidationError(
                f"Invalid strictness. Must be one of: {', '.join(SubLedgerStrictness.values)}"
            )
        return value
    
    def validate(self, attrs):
        company = attrs.get('company')
        account = attrs.get('account')
        
        # Ensure account belongs to the same company
        if account and company:
            if account.company_id != company.id:
                raise serializers.ValidationError({
                    'account': "Account must belong to the same company."
                })
        
        # Ensure at least one entity type is allowed if strictness is REQUIRED
        strictness = attrs.get('strictness', SubLedgerStrictness.OPTIONAL)
        if strictness == SubLedgerStrictness.REQUIRED:
            allow_flags = [
                attrs.get('allow_supplier', False),
                attrs.get('allow_customer', False),
                attrs.get('allow_employee', False),
                attrs.get('allow_project', False),
                attrs.get('allow_equipment', False),
                attrs.get('allow_warehouse', False),
            ]
            if not any(allow_flags):
                raise serializers.ValidationError(
                    "At least one entity type must be allowed when strictness is REQUIRED."
                )
        
        # Check for existing policy
        existing = AccountSubLedgerPolicy.objects.filter(
            company=company,
            account=account
        ).first()
        
        if existing:
            raise serializers.ValidationError({
                'account': f"A policy already exists for this account (ID: {existing.id})."
            })
        
        return attrs
    
    def create(self, validated_data):
        return AccountSubLedgerPolicy.objects.create(**validated_data)

class AccountSubLedgerPolicyUpdateSerializer(serializers.ModelSerializer):
    """Serializer for updating policy"""
    
    class Meta:
        model = AccountSubLedgerPolicy
        fields = [
            'strictness',
            'allow_supplier',
            'allow_customer',
            'allow_employee',
            'allow_project',
            'allow_equipment',
            'allow_warehouse',
            'is_active',
        ]

    def validate(self, attrs):
        instance = self.instance

        # Merge with existing values for validation
        strictness = attrs.get('strictness', instance.strictness if instance else SubLedgerStrictness.OPTIONAL)

        if strictness == SubLedgerStrictness.REQUIRED:
            allow_supplier = attrs.get('allow_supplier', instance.allow_supplier if instance else False)
            allow_customer = attrs.get('allow_customer', instance.allow_customer if instance else False)
            allow_employee = attrs.get('allow_employee', instance.allow_employee if instance else False)
            allow_project = attrs.get('allow_project', instance.allow_project if instance else False)
            allow_equipment = attrs.get('allow_equipment', instance.allow_equipment if instance else False)
            allow_warehouse = attrs.get('allow_warehouse', instance.allow_warehouse if instance else False)

            if not any([allow_supplier, allow_customer, allow_employee, allow_project, allow_equipment, allow_warehouse]):
                raise serializers.ValidationError(
                    "At least one entity type must be allowed when strictness is REQUIRED."
                )
        
        return attrs

class LedgerStatementLineSerializer(serializers.Serializer):
    """Serializer for individual ledger statement line"""
    date = serializers.DateField()
    doc_no = serializers.CharField()
    journal_entry_id = serializers.UUIDField()
    journal_name = serializers.CharField()
    reference = serializers.CharField(allow_null=True)
    description = serializers.CharField(allow_null=True)
    account_code = serializers.CharField()
    account_name = serializers.CharField()
    debit = serializers.DecimalField(max_digits=18, decimal_places=2)
    credit = serializers.DecimalField(max_digits=18, decimal_places=2)
    running_balance = serializers.DecimalField(max_digits=18, decimal_places=2)


class LedgerStatementSerializer(serializers.Serializer):
    """Serializer for complete subsidiary ledger statement"""
    subsidiary_entity_id = serializers.UUIDField()
    entity_type = serializers.CharField()
    entity_code = serializers.CharField()
    entity_name = serializers.CharField()
    company_name = serializers.CharField()
    
    date_from = serializers.DateField(allow_null=True)
    date_to = serializers.DateField(allow_null=True)
    account_filter = serializers.CharField(allow_null=True)
    
    opening_balance = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_debit = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_credit = serializers.DecimalField(max_digits=18, decimal_places=2)
    closing_balance = serializers.DecimalField(max_digits=18, decimal_places=2)
    
    transactions = LedgerStatementLineSerializer(many=True)
    transaction_count = serializers.IntegerField()

class AccountBreakdownItemSerializer(serializers.Serializer):
    """Serializer for individual breakdown item"""
    subsidiary_entity_id = serializers.UUIDField()
    entity_type = serializers.CharField()
    entity_code = serializers.CharField()
    entity_name = serializers.CharField()
    total_debit = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_credit = serializers.DecimalField(max_digits=18, decimal_places=2)
    net_balance = serializers.DecimalField(max_digits=18, decimal_places=2)
    transaction_count = serializers.IntegerField()


class AccountBreakdownSerializer(serializers.Serializer):
    """Serializer for account breakdown by subsidiary entity"""
    account_id = serializers.UUIDField()
    account_code = serializers.CharField()
    account_name = serializers.CharField()
    account_type = serializers.CharField()
    company_name = serializers.CharField()
    
    date_from = serializers.DateField(allow_null=True)
    date_to = serializers.DateField(allow_null=True)
    
    total_debit = serializers.DecimalField(max_digits=18, decimal_places=2)
    total_credit = serializers.DecimalField(max_digits=18, decimal_places=2)
    net_balance = serializers.DecimalField(max_digits=18, decimal_places=2)
    
    breakdown = AccountBreakdownItemSerializer(many=True)
    entity_count = serializers.IntegerField()