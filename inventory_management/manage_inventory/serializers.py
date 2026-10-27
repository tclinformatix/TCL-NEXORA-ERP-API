from rest_framework import serializers
from decimal import Decimal
from django.db.models import Q
from django.core.exceptions import ValidationError as DjangoValidationError
from ..models import (
    UnitOfMeasure, UoMConversion, ItemCategory, ItemSubCategory, Item,
    ItemSupplier, Batch, SerialNumber,ConversionType
)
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
    
    def validate(self, attrs):
        """Normalise (trim name and symbol; symbol case is kept) and ensure uniqueness per company"""
        company = attrs.get('company')
        # Normalise: trim the name and symbol. Symbol case is kept (e.g. 'kg', 'mL').
        name = (attrs.get('name') or '').strip()
        symbol = (attrs.get('symbol') or '').strip()
        attrs['name'] = name
        attrs['symbol'] = symbol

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
    
    def validate(self, attrs):
        """Normalise (trim name and symbol; symbol case is kept) and ensure uniqueness per company on update"""
        instance = self.instance
        company = instance.company
        name = (attrs.get('name', instance.name) or '').strip()
        symbol = (attrs.get('symbol', instance.symbol) or '').strip()
        if 'name' in attrs:
            attrs['name'] = name
        if 'symbol' in attrs:
            attrs['symbol'] = symbol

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


class UnitOfMeasureDetailSerializer(serializers.ModelSerializer):
    """Serializer for retrieving full details of a single unit of measure"""
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    conversions_as_from_count = serializers.SerializerMethodField()
    conversions_as_to_count = serializers.SerializerMethodField()

    class Meta:
        model = UnitOfMeasure
        fields = [
            'id', 'company', 'company_name',
            'name', 'symbol',
            'conversions_as_from_count', 'conversions_as_to_count',
        ]
        read_only_fields = fields

    def get_conversions_as_from_count(self, obj):
        return obj.conversions_from.count()

    def get_conversions_as_to_count(self, obj):
        return obj.conversions_to.count()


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
    wip_account_name = serializers.CharField(
        source='wip_account.name', read_only=True, allow_null=True
    )
    direct_cost_account_name = serializers.CharField(
        source='direct_cost_account.name', read_only=True, allow_null=True
    )
    sales_revenue_account_name = serializers.CharField(
        source='sales_revenue_account.name', read_only=True, allow_null=True
    )
    sales_return_account_name = serializers.CharField(
        source='sales_return_account.name', read_only=True, allow_null=True
    )
    sales_discount_account_name = serializers.CharField(
        source='sales_discount_account.name', read_only=True, allow_null=True
    )
    valuation_method_display = serializers.CharField(
        source='get_valuation_method_display', read_only=True
    )
    children_count = serializers.IntegerField(read_only=True)
    subcategory_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = ItemCategory
        fields = [
            'id', 'code', 'company', 'company_name', 'name', 'parent', 'parent_name',
            'valuation_method', 'valuation_method_display', 'inventory_account',
            'inventory_account_name', 'cogs_account', 'cogs_account_name',
            'adjustment_account', 'adjustment_account_name',
            'wip_account', 'wip_account_name',
            'direct_cost_account', 'direct_cost_account_name',
            'sales_revenue_account', 'sales_revenue_account_name',
            'sales_return_account', 'sales_return_account_name',
            'sales_discount_account', 'sales_discount_account_name', 'is_active',
            'category_priority', 'children_count','subcategory_count'
        ]
        read_only_fields = ['id', 'children_count']

class ItemCategoryCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating item category"""
    
    class Meta:
        model = ItemCategory
        fields = [
            'company', 'name', 'parent', 'valuation_method',
            'inventory_account', 'cogs_account', 'adjustment_account',
            'wip_account', 'direct_cost_account',
            'sales_revenue_account', 'sales_return_account', 'sales_discount_account',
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
        for account_field in ['inventory_account', 'cogs_account', 'adjustment_account',
                              'wip_account', 'direct_cost_account', 'sales_revenue_account',
                              'sales_return_account', 'sales_discount_account']:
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
            'cogs_account', 'adjustment_account', 'wip_account', 'direct_cost_account',
            'sales_revenue_account', 'sales_return_account', 'sales_discount_account',
            'is_active', 'category_priority'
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
        for account_field in ['inventory_account', 'cogs_account', 'adjustment_account',
                              'wip_account', 'direct_cost_account', 'sales_revenue_account',
                              'sales_return_account', 'sales_discount_account']:
            account = attrs.get(account_field)
            if account and account.company != company:
                raise serializers.ValidationError({
                    account_field: f"{account_field.replace('_', ' ').title()} must belong to the same company."
                })
        
        return attrs

class ItemCategoryDetailSerializer(serializers.ModelSerializer):
    """Serializer for retrieving full details of a single item category"""
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    parent_name = serializers.CharField(source='parent.name', read_only=True, allow_null=True)
    parent_code = serializers.CharField(source='parent.code', read_only=True, allow_null=True)
    inventory_account_name = serializers.CharField(
        source='inventory_account.name', read_only=True, allow_null=True
    )
    cogs_account_name = serializers.CharField(
        source='cogs_account.name', read_only=True, allow_null=True
    )
    adjustment_account_name = serializers.CharField(
        source='adjustment_account.name', read_only=True, allow_null=True
    )
    wip_account_name = serializers.CharField(
        source='wip_account.name', read_only=True, allow_null=True
    )
    direct_cost_account_name = serializers.CharField(
        source='direct_cost_account.name', read_only=True, allow_null=True
    )
    sales_revenue_account_name = serializers.CharField(
        source='sales_revenue_account.name', read_only=True, allow_null=True
    )
    sales_return_account_name = serializers.CharField(
        source='sales_return_account.name', read_only=True, allow_null=True
    )
    sales_discount_account_name = serializers.CharField(
        source='sales_discount_account.name', read_only=True, allow_null=True
    )
    valuation_method_display = serializers.CharField(
        source='get_valuation_method_display', read_only=True
    )
    children_count = serializers.SerializerMethodField()

    class Meta:
        model = ItemCategory
        fields = [
            'id', 'code', 'company', 'company_name', 'name',
            'parent', 'parent_name', 'parent_code',
            'valuation_method', 'valuation_method_display',
            'inventory_account', 'inventory_account_name',
            'cogs_account', 'cogs_account_name',
            'adjustment_account', 'adjustment_account_name',
            'wip_account', 'wip_account_name',
            'direct_cost_account', 'direct_cost_account_name',
            'sales_revenue_account', 'sales_revenue_account_name',
            'sales_return_account', 'sales_return_account_name',
            'sales_discount_account', 'sales_discount_account_name',
            'is_active', 'category_priority', 'children_count',
        ]
        read_only_fields = fields

    def get_children_count(self, obj):
        return obj.children_item_category.count()


class ItemSubCategoryListSerializer(serializers.ModelSerializer):
    """Serializer for listing item sub-categories"""
    category_name = serializers.CharField(source='category.name', read_only=True)
    category_code = serializers.CharField(source='category.code', read_only=True)
    company_name = serializers.CharField(source='category.company.company_name', read_only=True)
    item_count = serializers.IntegerField(read_only=True)
    
    class Meta:
        model = ItemSubCategory
        fields = [
            'id', 'category', 'category_name', 'category_code',
            'company_name', 'name','code','item_count',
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


class ItemSubCategoryDetailSerializer(serializers.ModelSerializer):
    """Serializer for retrieving full details of a single item sub-category"""
    category_name = serializers.CharField(source='category.name', read_only=True)
    category_code = serializers.CharField(source='category.code', read_only=True)
    company = serializers.UUIDField(source='category.company.id', read_only=True)
    company_name = serializers.CharField(source='category.company.company_name', read_only=True)
    items_count = serializers.SerializerMethodField()

    class Meta:
        model = ItemSubCategory
        fields = [
            'id', 'name','code',
            'category', 'category_name', 'category_code',
            'company', 'company_name',
            'items_count',
        ]
        read_only_fields = fields

    def get_items_count(self, obj):
        return obj.items.count()


# ============================================================================
# ITEM SERIALIZERS
# ============================================================================

class ItemListSerializer(serializers.ModelSerializer):
    """Serializer for listing items with related data"""
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    category_id = serializers.CharField(source='sub_category.category.pk',read_only=True)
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
            'category_id','category_name', 'category_code', 'sub_category_name', 'name',
            'base_uom', 'base_uom_name','base_uom_symbol', 'purchase_uom','purchase_uom_name','purchase_uom_symbol',
            'sale_uom', 'sale_uom_name','sale_uom_symbol', 'is_stock_item', 'is_service',
            'is_producible', 'is_tool', 'min_stock_level', 'reorder_qty',
            'is_batch_tracked', 'is_serial_tracked',
            'barcode', 'brand', 'manufacturer', 'hs_code', 'image_url',
            'default_warehouse', 'valuation_method_override', 'is_active'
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
    suppliers = serializers.SerializerMethodField()
    preferred_supplier = serializers.SerializerMethodField()
    inventory_account = serializers.SerializerMethodField()
    cogs_account = serializers.SerializerMethodField()
    adjustment_account = serializers.SerializerMethodField()

    class Meta:
        model = Item
        fields = '__all__'

    def get_inventory_account(self,obj):
        if obj.sub_category.category.inventory_account:
            return {
                'account_id':obj.sub_category.category.inventory_account.pk,
                'account_name':obj.sub_category.category.inventory_account.name,
                'account_code':obj.sub_category.category.inventory_account.code
            }
        return None
    
    def get_cogs_account(self,obj):
        if obj.sub_category.category.cogs_account:
            return {
                'account_id':obj.sub_category.category.inventory_account.pk,
                'account_name':obj.sub_category.category.cogs_account.name,
                'account_code':obj.sub_category.category.cogs_account.code
            }
        return None
    
    def get_adjustment_account(self,obj):
        if obj.sub_category.category.adjustment_account:
            return {
                'account_id':obj.sub_category.category.inventory_account.pk,
                'account_name':obj.sub_category.category.adjustment_account.name,
                'account_code':obj.sub_category.category.adjustment_account.code
            }
        return None

    def get_suppliers(self, obj):
        return ItemSupplierListSerializer(obj.suppliers.all(), many=True).data

    def get_preferred_supplier(self, obj):
        preferred = obj.suppliers.filter(is_preferred=True).first()
        return ItemSupplierListSerializer(preferred).data if preferred else None
    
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
            'company', 'sub_category', 'name', 'base_uom',
            'purchase_uom', 'sale_uom', 'is_stock_item', 'is_service',
            'is_producible', 'is_tool', 'min_stock_level', 'reorder_qty',
            'is_batch_tracked', 'is_serial_tracked',
            'barcode', 'description', 'specification', 'brand', 'manufacturer',
            'weight', 'weight_uom', 'length', 'width', 'height', 'hs_code',
            'default_tax_code', 'image_url', 'default_warehouse',
            'valuation_method_override', 'is_active'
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
        """Custom validation for item creation"""
        company = attrs.get('company')
        sub_category = attrs.get('sub_category')
        base_uom = attrs.get('base_uom')
        purchase_uom = attrs.get('purchase_uom')
        sale_uom = attrs.get('sale_uom')
        
        # Sub-category must belong to same company
        if sub_category.category.company != company:
            raise serializers.ValidationError({
                'sub_category': "Sub-category must belong to the same company."
            })
        
        # UOMs must belong to same company
        weight_uom = attrs.get('weight_uom')
        for uom_field, uom in [
            ('base_uom', base_uom), ('purchase_uom', purchase_uom),
            ('sale_uom', sale_uom), ('weight_uom', weight_uom),
        ]:
            if uom and uom.company != company:
                raise serializers.ValidationError({
                    uom_field: f"{uom_field.replace('_', ' ').title()} must belong to the same company."
                })

        # Default tax code must belong to same company
        default_tax_code = attrs.get('default_tax_code')
        if default_tax_code and default_tax_code.company != company:
            raise serializers.ValidationError({
                'default_tax_code': "Default tax code must belong to the same company."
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
            'is_serial_tracked',
            'barcode', 'description', 'specification', 'brand', 'manufacturer',
            'weight', 'weight_uom', 'length', 'width', 'height', 'hs_code',
            'default_tax_code', 'image_url', 'default_warehouse',
            'valuation_method_override', 'is_active'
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
        weight_uom = attrs.get('weight_uom', instance.weight_uom)
        for uom_field, uom in [
            ('base_uom', base_uom), ('purchase_uom', purchase_uom),
            ('sale_uom', sale_uom), ('weight_uom', weight_uom),
        ]:
            if uom and uom.company != company:
                raise serializers.ValidationError({
                    uom_field: f"{uom_field.replace('_', ' ').title()} must belong to the same company."
                })

        # Default tax code must belong to same company
        default_tax_code = attrs.get('default_tax_code', instance.default_tax_code)
        if default_tax_code and default_tax_code.company != company:
            raise serializers.ValidationError({
                'default_tax_code': "Default tax code must belong to the same company."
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


# ============================================================================
# UOM CONVERSION SERIALIZERS
# ============================================================================

class UoMConversionListSerializer(serializers.ModelSerializer):
    """Serializer for listing UoM conversions"""
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    from_uom_name = serializers.CharField(source='from_uom.name', read_only=True)
    from_uom_symbol = serializers.CharField(source='from_uom.symbol', read_only=True)
    to_uom_name = serializers.CharField(source='to_uom.name', read_only=True)
    to_uom_symbol = serializers.CharField(source='to_uom.symbol', read_only=True)
    conversion_type_display = serializers.CharField(source='get_conversion_type_display', read_only=True)

    class Meta:
        model = UoMConversion
        fields = [
            'id', 'company', 'company_name', 'from_uom', 'from_uom_name', 'from_uom_symbol',
            'to_uom', 'to_uom_name', 'to_uom_symbol', 'conversion_type', 'conversion_type_display',
            'factor', 'formula', 'inverse_formula', 'is_active',
        ]
        read_only_fields = ['id']


def _validate_conversion_payload(conversion_type, factor, formula, inverse_formula):
    """
    Shared FACTOR/FORMULA validation. FACTOR requires factor > 0; FORMULA
    requires a formula that passes the safe-AST validator (and validates the
    optional inverse_formula too). Returns nothing; raises on error.
    """
    from .utils.uom_formula import validate_formula

    if conversion_type == ConversionType.FORMULA:
        if not formula or not str(formula).strip():
            raise serializers.ValidationError({'formula': "A formula is required for FORMULA conversions."})
        try:
            validate_formula(formula)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({'formula': exc.messages})
        if inverse_formula and str(inverse_formula).strip():
            try:
                validate_formula(inverse_formula)
            except DjangoValidationError as exc:
                raise serializers.ValidationError({'inverse_formula': exc.messages})
    else:  # FACTOR
        if factor is None or factor <= 0:
            raise serializers.ValidationError({'factor': "Conversion factor must be greater than 0."})


class UoMConversionCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating a UoM conversion"""

    class Meta:
        model = UoMConversion
        fields = [
            'company', 'from_uom', 'to_uom', 'conversion_type',
            'factor', 'formula', 'inverse_formula', 'is_active',
        ]

    def validate(self, attrs):
        company = attrs.get('company')
        from_uom = attrs.get('from_uom')
        to_uom = attrs.get('to_uom')
        conversion_type = attrs.get('conversion_type', ConversionType.FACTOR)

        if from_uom == to_uom:
            raise serializers.ValidationError({'to_uom': "from_uom and to_uom must be different."})

        for field, uom in [('from_uom', from_uom), ('to_uom', to_uom)]:
            if uom and uom.company != company:
                raise serializers.ValidationError({field: "Unit of measure must belong to the same company."})

        if UoMConversion.objects.filter(company=company, from_uom=from_uom, to_uom=to_uom).exists():
            raise serializers.ValidationError(
                "A conversion between these units already exists for this company."
            )

        _validate_conversion_payload(
            conversion_type, attrs.get('factor'), attrs.get('formula'), attrs.get('inverse_formula')
        )
        return attrs


class UoMConversionUpdateSerializer(serializers.ModelSerializer):
    """Serializer for updating a UoM conversion"""

    class Meta:
        model = UoMConversion
        fields = ['conversion_type', 'factor', 'formula', 'inverse_formula', 'is_active']

    def validate(self, attrs):
        instance = self.instance
        conversion_type = attrs.get('conversion_type', instance.conversion_type)
        factor = attrs.get('factor', instance.factor)
        formula = attrs.get('formula', instance.formula)
        inverse_formula = attrs.get('inverse_formula', instance.inverse_formula)

        _validate_conversion_payload(conversion_type, factor, formula, inverse_formula)
        return attrs
    
class UoMConversionDetailSerializer(serializers.ModelSerializer):
    """Serializer for updating a UoM conversion"""

    class Meta:
        model = UoMConversion
        fields = ['id','from_uom','to_uom','conversion_type','factor',
                  'formula','inverse_formula','is_active','created_at','updated_at']


# ============================================================================
# ITEM SUPPLIER SERIALIZERS
# ============================================================================

class ItemSupplierListSerializer(serializers.ModelSerializer):
    """Serializer for listing an item's suppliers"""
    supplier_name = serializers.CharField(source='supplier.supplier_name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)

    class Meta:
        model = ItemSupplier
        fields = [
            'id', 'item', 'item_sku', 'supplier', 'supplier_name', 'supplier_sku',
            'last_purchase_price', 'lead_time_days', 'is_preferred',
        ]
        read_only_fields = ['id']


class ItemSupplierCreateSerializer(serializers.ModelSerializer):
    """Serializer for linking a supplier to an item"""

    class Meta:
        model = ItemSupplier
        fields = [
            'item', 'supplier', 'supplier_sku', 'last_purchase_price',
            'lead_time_days', 'is_preferred',
        ]

    def validate(self, attrs):
        item = attrs.get('item')
        supplier = attrs.get('supplier')

        # Same company
        if supplier and item and supplier.company_id != item.company_id:
            raise serializers.ValidationError({'supplier': "Supplier must belong to the same company as the item."})

        # No duplicate link
        if ItemSupplier.objects.filter(item=item, supplier=supplier).exists():
            raise serializers.ValidationError("This supplier is already linked to the item.")

        return attrs


class ItemSupplierUpdateSerializer(serializers.ModelSerializer):
    """Serializer for updating an item-supplier link"""

    class Meta:
        model = ItemSupplier
        fields = ['supplier_sku', 'last_purchase_price', 'lead_time_days', 'is_preferred']


# ============================================================================
# BATCH & SERIAL SERIALIZERS
# ============================================================================

class BatchListSerializer(serializers.ModelSerializer):
    """Serializer for listing batches"""
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    item_name = serializers.CharField(source='item.name', read_only=True)

    class Meta:
        model = Batch
        fields = [
            'id', 'company', 'item', 'item_sku', 'item_name', 'batch_number',
            'manufacture_date', 'expiry_date', 'is_active',
        ]
        read_only_fields = ['id']


class BatchCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating a batch"""

    class Meta:
        model = Batch
        fields = ['company', 'item', 'batch_number', 'manufacture_date', 'expiry_date', 'is_active']

    def validate(self, attrs):
        company = attrs.get('company')
        item = attrs.get('item')

        if item and item.company_id != company.id:
            raise serializers.ValidationError({'item': "Item must belong to the same company."})

        if item and not item.is_batch_tracked:
            raise serializers.ValidationError({'item': "Item is not batch-tracked; enable is_batch_tracked first."})

        if Batch.objects.filter(item=item, batch_number__iexact=attrs.get('batch_number')).exists():
            raise serializers.ValidationError({'batch_number': "This batch number already exists for the item."})

        return attrs


class BatchUpdateSerializer(serializers.ModelSerializer):
    """Serializer for updating a batch"""

    class Meta:
        model = Batch
        fields = ['manufacture_date', 'expiry_date', 'is_active']


class SerialNumberListSerializer(serializers.ModelSerializer):
    """Serializer for listing serial numbers"""
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    item_name = serializers.CharField(source='item.name', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = SerialNumber
        fields = [
            'id', 'company', 'item', 'item_sku', 'item_name', 'serial_no',
            'status', 'status_display', 'is_active',
        ]
        read_only_fields = ['id']


class SerialNumberCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating a serial number"""

    class Meta:
        model = SerialNumber
        fields = ['company', 'item', 'serial_no', 'status', 'is_active']

    def validate(self, attrs):
        company = attrs.get('company')
        item = attrs.get('item')

        if item and item.company_id != company.id:
            raise serializers.ValidationError({'item': "Item must belong to the same company."})

        if item and not item.is_serial_tracked:
            raise serializers.ValidationError({'item': "Item is not serial-tracked; enable is_serial_tracked first."})

        if SerialNumber.objects.filter(item=item, serial_no__iexact=attrs.get('serial_no')).exists():
            raise serializers.ValidationError({'serial_no': "This serial number already exists for the item."})

        return attrs


class SerialNumberUpdateSerializer(serializers.ModelSerializer):
    """Serializer for updating a serial number"""

    class Meta:
        model = SerialNumber
        fields = ['status', 'is_active']