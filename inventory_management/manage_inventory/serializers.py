from rest_framework import serializers
from decimal import Decimal
from django.db.models import Q
from ..models import UnitOfMeasure, ItemCategory, ItemSubCategory, Item
from accounting.models import Account
from snapshot.models import CompanyModelSnapShot

class UnitOfMeasureListSerializer(serializers.ModelSerializer):
    """Serializer for listing units of measure"""
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    
    class Meta:
        model = UnitOfMeasure
        fields = ['id', 'company', 'company_name', 'name', 'symbol']
        read_only_fields = ['id']


class UnitOfMeasureCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating unit of measure"""
    
    class Meta:
        model = UnitOfMeasure
        fields = ['company', 'name', 'symbol']
    
    def validate_symbol(self, value):
        """Ensure symbol is uppercase and clean"""
        return value.strip().upper()
    
    def validate(self, attrs):
        """Ensure unique name and symbol per company"""
        company = attrs.get('company')
        name = attrs.get('name')
        symbol = attrs.get('symbol')
        
        # Check for duplicate name in same company
        if UnitOfMeasure.objects.filter(company=company, name__iexact=name).exists():
            raise serializers.ValidationError({
                'name': f"Unit of measure with name '{name}' already exists for this company."
            })
        
        # Check for duplicate symbol in same company
        if UnitOfMeasure.objects.filter(company=company, symbol__iexact=symbol).exists():
            raise serializers.ValidationError({
                'symbol': f"Unit of measure with symbol '{symbol}' already exists for this company."
            })
        
        return attrs

class UnitOfMeasureUpdateSerializer(serializers.ModelSerializer):
    """Serializer for updating unit of measure"""
    
    class Meta:
        model = UnitOfMeasure
        fields = ['name', 'symbol']
    
    def validate_symbol(self, value):
        """Ensure symbol is uppercase and clean"""
        return value.strip().upper()
    
    def validate(self, attrs):
        """Ensure unique name and symbol per company on update"""
        instance = self.instance
        company = instance.company
        name = attrs.get('name', instance.name)
        symbol = attrs.get('symbol', instance.symbol)
        
        # Check for duplicate name (excluding current instance)
        if UnitOfMeasure.objects.filter(
            company=company, name__iexact=name
        ).exclude(id=instance.id).exists():
            raise serializers.ValidationError({
                'name': f"Unit of measure with name '{name}' already exists for this company."
            })
        
        # Check for duplicate symbol (excluding current instance)
        if UnitOfMeasure.objects.filter(
            company=company, symbol__iexact=symbol
        ).exclude(id=instance.id).exists():
            raise serializers.ValidationError({
                'symbol': f"Unit of measure with symbol '{symbol}' already exists for this company."
            })
        
        return attrs

class ItemCategoryListSerializer(serializers.ModelSerializer):
    """Serializer for listing item categories"""
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    parent_name = serializers.CharField(source='parent.name', read_only=True, allow_null=True)
    inventory_account_name = serializers.CharField(
        source='inventory_account.name', read_only=True, allow_null=True
    )
    cogs_account_name = serializers.CharField(
        source='cogs_account.name', read_only=True, allow_null=True
    )
    adjustment_account_name = serializers.CharField(
        source='adjustment_account.name', read_only=True, allow_null=True
    )
    valuation_method_display = serializers.CharField(
        source='get_valuation_method_display', read_only=True
    )
    children_count = serializers.IntegerField(read_only=True)
    
    class Meta:
        model = ItemCategory
        fields = [
            'id', 'code', 'company', 'company_name', 'name', 'parent', 'parent_name',
            'valuation_method', 'valuation_method_display', 'inventory_account',
            'inventory_account_name', 'cogs_account', 'cogs_account_name',
            'adjustment_account', 'adjustment_account_name', 'is_active',
            'category_priority', 'children_count'
        ]
        read_only_fields = ['id', 'children_count']

class ItemCategoryCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating item category"""
    
    class Meta:
        model = ItemCategory
        fields = [
            'code', 'company', 'name', 'parent', 'valuation_method',
            'inventory_account', 'cogs_account', 'adjustment_account',
            'is_active', 'category_priority'
        ]
    
    def validate_code(self, value):
        """Ensure code is uppercase and clean"""
        return value.strip().upper()
    
    def validate(self, attrs):
        """Custom validation for category creation"""
        company = attrs.get('company')
        code = attrs.get('code')
        parent = attrs.get('parent')
        
        # Check for duplicate code
        if ItemCategory.objects.filter(code__iexact=code).exists():
            raise serializers.ValidationError({
                'code': f"Item category with code '{code}' already exists."
            })
        
        # Validate parent belongs to same company
        if parent and parent.company != company:
            raise serializers.ValidationError({
                'parent': "Parent category must belong to the same company."
            })
        
        # Prevent circular reference
        if parent:
            current = parent
            while current:
                if current.parent and current.parent.id == attrs.get('id'):
                    raise serializers.ValidationError({
                        'parent': "Circular reference detected in parent hierarchy."
                    })
                current = current.parent
        
        # Validate accounts belong to same company
        for account_field in ['inventory_account', 'cogs_account', 'adjustment_account']:
            account = attrs.get(account_field)
            if account and account.company != company:
                raise serializers.ValidationError({
                    account_field: f"{account_field.replace('_', ' ').title()} must belong to the same company."
                })
        
        return attrs

class ItemCategoryUpdateSerializer(serializers.ModelSerializer):
    """Serializer for updating item category"""
    
    class Meta:
        model = ItemCategory
        fields = [
            'name', 'parent', 'valuation_method', 'inventory_account',
            'cogs_account', 'adjustment_account', 'is_active', 'category_priority'
        ]
    
    def validate(self, attrs):
        """Custom validation for category update"""
        instance = self.instance
        company = instance.company
        parent = attrs.get('parent', instance.parent)
        
        # Validate parent belongs to same company
        if parent and parent.company != company:
            raise serializers.ValidationError({
                'parent': "Parent category must belong to the same company."
            })
        
        # Prevent circular reference and self-reference
        if parent:
            if parent.id == instance.id:
                raise serializers.ValidationError({
                    'parent': "A category cannot be its own parent."
                })
            
            current = parent
            while current:
                if current.parent and current.parent.id == instance.id:
                    raise serializers.ValidationError({
                        'parent': "Circular reference detected in parent hierarchy."
                    })
                current = current.parent
        
        # Validate accounts belong to same company
        for account_field in ['inventory_account', 'cogs_account', 'adjustment_account']:
            account = attrs.get(account_field)
            if account and account.company != company:
                raise serializers.ValidationError({
                    account_field: f"{account_field.replace('_', ' ').title()} must belong to the same company."
                })
        
        return attrs

class ItemSubCategoryListSerializer(serializers.ModelSerializer):
    """Serializer for listing item sub-categories"""
    category_name = serializers.CharField(source='category.name', read_only=True)
    category_code = serializers.CharField(source='category.code', read_only=True)
    company_name = serializers.CharField(source='category.company.company_name', read_only=True)
    
    class Meta:
        model = ItemSubCategory
        fields = [
            'id', 'category', 'category_name', 'category_code',
            'company_name', 'name'
        ]
        read_only_fields = ['id']


class ItemSubCategoryCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating item sub-category"""
    
    class Meta:
        model = ItemSubCategory
        fields = ['category', 'name']
    
    def validate(self, attrs):
        """Ensure unique name per category"""
        category = attrs.get('category')
        name = attrs.get('name')
        
        if ItemSubCategory.objects.filter(category=category, name__iexact=name).exists():
            raise serializers.ValidationError({
                'name': f"Sub-category with name '{name}' already exists in this category."
            })
        
        return attrs


class ItemSubCategoryUpdateSerializer(serializers.ModelSerializer):
    """Serializer for updating item sub-category"""
    
    class Meta:
        model = ItemSubCategory
        fields = ['name']
    
    def validate(self, attrs):
        """Ensure unique name per category on update"""
        instance = self.instance
        name = attrs.get('name', instance.name)
        
        if ItemSubCategory.objects.filter(
            category=instance.category, name__iexact=name
        ).exclude(id=instance.id).exists():
            raise serializers.ValidationError({
                'name': f"Sub-category with name '{name}' already exists in this category."
            })
        
        return attrs


# ============================================================================
# ITEM SERIALIZERS
# ============================================================================

class ItemListSerializer(serializers.ModelSerializer):
    """Serializer for listing items with related data"""
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    category_name = serializers.CharField(source='sub_category.category.name', read_only=True)
    category_code = serializers.CharField(source='sub_category.category.code', read_only=True)
    sub_category_name = serializers.CharField(source='sub_category.name', read_only=True)
    base_uom_name = serializers.CharField(source='base_uom.name', read_only=True)
    base_uom_symbol = serializers.CharField(source='base_uom.symbol', read_only=True)
    purchase_uom_name = serializers.CharField(source='purchase_uom.name', read_only=True)
    purchase_uom_symbol = serializers.CharField(source='purchase_uom.symbol', read_only=True)
    sale_uom_name = serializers.CharField(source='sale_uom.name', read_only=True)
    sale_uom_symbol = serializers.CharField(source='sale_uom.symbol', read_only=True)
    
    class Meta:
        model = Item
        fields = [
            'id', 'sku', 'company', 'company_name', 'sub_category',
            'category_name', 'category_code', 'sub_category_name', 'name',
            'base_uom', 'base_uom_name','base_uom_symbol', 'purchase_uom','purchase_uom_name','purchase_uom_symbol',
            'sale_uom', 'sale_uom_name','sale_uom_symbol', 'is_stock_item', 'is_service',
            'is_producible', 'is_tool', 'min_stock_level', 'reorder_qty',
            'is_batch_tracked', 'is_serial_tracked', 'is_active'
        ]
        read_only_fields = ['id']


class ItemDetailSerializer(serializers.ModelSerializer):
    """Detailed serializer for single item view"""
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    category = serializers.SerializerMethodField()
    sub_category_detail = serializers.SerializerMethodField()
    base_uom_detail = serializers.SerializerMethodField()
    purchase_uom_detail = serializers.SerializerMethodField()
    sale_uom_detail = serializers.SerializerMethodField()
    
    class Meta:
        model = Item
        fields = '__all__'
    
    def get_category(self, obj):
        return {
            'id': str(obj.sub_category.category.id),
            'code': obj.sub_category.category.code,
            'name': obj.sub_category.category.name,
        }
    
    def get_sub_category_detail(self, obj):
        return {
            'id': str(obj.sub_category.id),
            'name': obj.sub_category.name,
        }
    
    def get_base_uom_detail(self, obj):
        return {
            'id': str(obj.base_uom.id),
            'name': obj.base_uom.name,
            'symbol': obj.base_uom.symbol,
        }
    
    def get_purchase_uom_detail(self, obj):
        return {
            'id': str(obj.purchase_uom.id),
            'name': obj.purchase_uom.name,
            'symbol': obj.purchase_uom.symbol,
        }
    
    def get_sale_uom_detail(self, obj):
        return {
            'id': str(obj.sale_uom.id),
            'name': obj.sale_uom.name,
            'symbol': obj.sale_uom.symbol,
        }


class ItemCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating items"""
    
    class Meta:
        model = Item
        fields = [
            'sku', 'company', 'sub_category', 'name', 'base_uom',
            'purchase_uom', 'sale_uom', 'is_stock_item', 'is_service',
            'is_producible', 'is_tool', 'min_stock_level', 'reorder_qty',
            'is_batch_tracked', 'is_serial_tracked', 'is_active'
        ]
    
    def validate_sku(self, value):
        """Ensure SKU is uppercase and clean"""
        return value.strip().upper()
    
    def validate_min_stock_level(self, value):
        """Ensure minimum stock level is not negative"""
        if value < 0:
            raise serializers.ValidationError("Minimum stock level cannot be less than 0.")
        return value
    
    def validate_reorder_qty(self, value):
        """Ensure reorder quantity is not negative"""
        if value < 0:
            raise serializers.ValidationError("Reorder quantity cannot be less than 0.")
        return value
    
    def validate(self, attrs):
        """Custom validation for item creation"""
        company = attrs.get('company')
        sku = attrs.get('sku')
        sub_category = attrs.get('sub_category')
        base_uom = attrs.get('base_uom')
        purchase_uom = attrs.get('purchase_uom')
        sale_uom = attrs.get('sale_uom')
        
        # SKU must be unique per company
        if Item.objects.filter(company=company, sku__iexact=sku).exists():
            raise serializers.ValidationError({
                'sku': f"Item with SKU '{sku}' already exists for this company."
            })
        
        # Sub-category must belong to same company
        if sub_category.category.company != company:
            raise serializers.ValidationError({
                'sub_category': "Sub-category must belong to the same company."
            })
        
        # UOMs must belong to same company
        for uom_field, uom in [('base_uom', base_uom), ('purchase_uom', purchase_uom), ('sale_uom', sale_uom)]:
            if uom and uom.company != company:
                raise serializers.ValidationError({
                    uom_field: f"{uom_field.replace('_', ' ').title()} must belong to the same company."
                })
        
        # At least one item type must be selected
        if not any([
            attrs.get('is_stock_item'),
            attrs.get('is_service'),
            attrs.get('is_producible'),
            attrs.get('is_tool')
        ]):
            raise serializers.ValidationError(
                "At least one item type must be selected (stock item, service, producible, or tool)."
            )
        
        # Stock items cannot be services
        if attrs.get('is_stock_item') and attrs.get('is_service'):
            raise serializers.ValidationError(
                "An item cannot be both a stock item and a service."
            )
        
        return attrs


class ItemUpdateSerializer(serializers.ModelSerializer):
    """Serializer for updating items"""
    
    class Meta:
        model = Item
        fields = [
            'sub_category', 'name', 'base_uom', 'purchase_uom', 'sale_uom',
            'is_stock_item', 'is_service', 'is_producible', 'is_tool',
            'min_stock_level', 'reorder_qty', 'is_batch_tracked',
            'is_serial_tracked', 'is_active'
        ]
    
    def validate_min_stock_level(self, value):
        """Ensure minimum stock level is not negative"""
        if value < 0:
            raise serializers.ValidationError("Minimum stock level cannot be less than 0.")
        return value
    
    def validate_reorder_qty(self, value):
        """Ensure reorder quantity is not negative"""
        if value < 0:
            raise serializers.ValidationError("Reorder quantity cannot be less than 0.")
        return value
    
    def validate(self, attrs):
        """Custom validation for item update"""
        instance = self.instance
        company = instance.company
        sub_category = attrs.get('sub_category', instance.sub_category)
        base_uom = attrs.get('base_uom', instance.base_uom)
        purchase_uom = attrs.get('purchase_uom', instance.purchase_uom)
        sale_uom = attrs.get('sale_uom', instance.sale_uom)
        
        # Sub-category must belong to same company
        if sub_category.category.company != company:
            raise serializers.ValidationError({
                'sub_category': "Sub-category must belong to the same company."
            })
        
        # UOMs must belong to same company
        for uom_field, uom in [('base_uom', base_uom), ('purchase_uom', purchase_uom), ('sale_uom', sale_uom)]:
            if uom and uom.company != company:
                raise serializers.ValidationError({
                    uom_field: f"{uom_field.replace('_', ' ').title()} must belong to the same company."
                })
        
        # At least one item type must be selected
        is_stock = attrs.get('is_stock_item', instance.is_stock_item)
        is_service = attrs.get('is_service', instance.is_service)
        is_producible = attrs.get('is_producible', instance.is_producible)
        is_tool = attrs.get('is_tool', instance.is_tool)
        
        if not any([is_stock, is_service, is_producible, is_tool]):
            raise serializers.ValidationError(
                "At least one item type must be selected (stock item, service, producible, or tool)."
            )
        
        # Stock items cannot be services
        if is_stock and is_service:
            raise serializers.ValidationError(
                "An item cannot be both a stock item and a service."
            )
        
        return attrs