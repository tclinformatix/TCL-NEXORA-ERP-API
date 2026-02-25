from django.db import transaction
from django.db.models import Count, Q, Prefetch, Sum, F, Case, When, DecimalField, Value
from django.core.exceptions import ValidationError
from decimal import Decimal
import logging

from audit.mixins import AuditLogMixin
from ...models import UnitOfMeasure, ItemCategory, ItemSubCategory, Item
from ..serializers import (
    UnitOfMeasureListSerializer, UnitOfMeasureCreateSerializer, UnitOfMeasureUpdateSerializer,
    ItemCategoryListSerializer, ItemCategoryCreateSerializer, ItemCategoryUpdateSerializer,
    ItemSubCategoryListSerializer, ItemSubCategoryCreateSerializer, ItemSubCategoryUpdateSerializer,
    ItemListSerializer, ItemDetailSerializer, ItemCreateSerializer, ItemUpdateSerializer
)
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

logger = logging.getLogger(__name__)

class InventoryUtils:
    """Utility class for inventory operations"""
    
    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_access_service_utils = UserAccessServiceUtils(request)
    
    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)
    
    def _get_company(self):
        """Get user's company from request"""
        company = self.user_access_service_utils.get_user_company()[0]
        if not company:
            raise ValidationError("User company not found.")
        return company
    
    def get_uom_queryset(self):
        """Get optimized queryset for UOM"""
        return UnitOfMeasure.objects.select_related('company').all()
    
    def get_uoms(self, company):
        """Get all UOMs for a company with optional filters"""
        qs = self.get_uom_queryset().filter(company=company)
        
        # Optional filters
        search = self.request.query_params.get('search')
        if search:
            qs = qs.filter(
                Q(name__icontains=search) |
                Q(symbol__icontains=search)
            )
        
        return UnitOfMeasureListSerializer(qs, many=True).data
    
    @transaction.atomic
    def create_uom(self, payload: dict):
        """Create a new unit of measure"""
        serializer = UnitOfMeasureCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        
        # Audit log
        self.audit_logger.log_action(
            request=self.request,
            action='CREATE',
            instance=instance
        )
        
        return UnitOfMeasureListSerializer(instance).data
    
    @transaction.atomic
    def update_uom(self, uom: UnitOfMeasure, payload: dict, partial: bool = False):
        """Update a unit of measure"""
        serializer = UnitOfMeasureUpdateSerializer(
            uom, data=payload, partial=partial
        )
        
        if not serializer.is_valid():
            errors = serializer.errors
            first_error = next(iter(errors.values()))[0] if errors else "Validation failed"
            return False, str(first_error), None
        
        instance = serializer.save()
        
        # Audit log
        self.audit_logger.log_action(
            request=self.request,
            action='UPDATE',
            instance=instance
        )
        
        return True, f"Unit of measure '{instance.name}' updated successfully.", UnitOfMeasureListSerializer(instance).data
    
    @transaction.atomic
    def delete_uom(self, uom: UnitOfMeasure):
        """Delete a unit of measure if not in use"""
        # Check if UOM is in use
        if Item.objects.filter(
            Q(base_uom=uom) | Q(purchase_uom=uom) | Q(sale_uom=uom)
        ).exists():
            return False, f"Cannot delete UOM '{uom.name}'. It is currently in use by one or more items."
        
        uom_name = uom.name
        
        # Audit log before deletion
        self.audit_logger.log_action(
            request=self.request,
            action='DELETE',
            instance=uom
        )
        
        uom.delete()
        return True, f"Unit of measure '{uom_name}' deleted successfully."
    
    def get_category_queryset(self):
        """Get optimized queryset for categories"""
        return ItemCategory.objects.select_related(
            'company', 'parent', 'inventory_account', 'cogs_account', 'adjustment_account'
        ).annotate(
            children_count=Count('children_item_category')
        ).order_by('-category_priority')
    
    def get_categories(self, company):
        """Get all categories for a company with optional filters"""
        qs = self.get_category_queryset().filter(company=company)
        
        # Optional filters
        search = self.request.query_params.get('search')
        parent_id = self.request.query_params.get('parent_id')
        valuation_method = self.request.query_params.get('valuation_method')
        is_active = self.request.query_params.get('is_active')
        
        if search:
            qs = qs.filter(
                Q(name__icontains=search) |
                Q(code__icontains=search)
            )
        
        if parent_id:
            if parent_id.lower() == 'null':
                qs = qs.filter(parent__isnull=True)
            else:
                qs = qs.filter(parent_id=parent_id)
        
        if valuation_method:
            qs = qs.filter(valuation_method=valuation_method)
        
        if is_active is not None:
            is_active_bool = is_active.lower() in ['true', '1', 'yes']
            qs = qs.filter(is_active=is_active_bool)
        
        return ItemCategoryListSerializer(qs, many=True).data
    
    @transaction.atomic
    def create_category(self, payload: dict):
        """Create a new item category"""
        serializer = ItemCategoryCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        
        # Audit log
        self.audit_logger.log_action(
            request=self.request,
            action='CREATE',
            instance=instance
        )
        
        return ItemCategoryListSerializer(instance).data
    
    @transaction.atomic
    def update_category(self, category: ItemCategory, payload: dict, partial: bool = False):
        """Update an item category"""
        serializer = ItemCategoryUpdateSerializer(
            category, data=payload, partial=partial
        )
        
        if not serializer.is_valid():
            errors = serializer.errors
            first_error = next(iter(errors.values()))[0] if errors else "Validation failed"
            return False, str(first_error), None
        
        instance = serializer.save()
        
        # Audit log
        self.audit_logger.log_action(
            request=self.request,
            action='UPDATE',
            instance=instance
        )
        
        return True, f"Category '{instance.name}' updated successfully.", ItemCategoryListSerializer(instance).data
    
    @transaction.atomic
    def delete_category(self, category: ItemCategory):
        """Delete a category if not in use"""
        # Check if category has sub-categories
        if ItemSubCategory.objects.filter(category=category).exists():
            return False, f"Cannot delete category '{category.name}'. It has associated sub-categories."
        
        # Check if category has children
        if ItemCategory.objects.filter(parent=category).exists():
            return False, f"Cannot delete category '{category.name}'. It has child categories."
        
        category_name = category.name
        
        # Audit log before deletion
        self.audit_logger.log_action(
            request=self.request,
            action='DELETE',
            instance=category
        )
        
        category.delete()
        return True, f"Category '{category_name}' deleted successfully."
    
    @transaction.atomic
    def toggle_category_status(self, category: ItemCategory):
        """Toggle category active status"""
        category.is_active = not category.is_active
        category.save()
        
        # Audit log
        self.audit_logger.log_action(
            request=self.request,
            action='UPDATE',
            instance=category,
            operation="Status Toggle"
        )
        
        status = "activated" if category.is_active else "deactivated"
        return True, f"Category '{category.name}' {status} successfully."
    
    def get_subcategory_queryset(self):
        """Get optimized queryset for sub-categories"""
        return ItemSubCategory.objects.select_related(
            'category', 'category__company'
        )
    
    def get_subcategories(self, company):
        """Get all sub-categories for a company with optional filters"""
        qs = self.get_subcategory_queryset().filter(category__company=company)
        
        # Optional filters
        search = self.request.query_params.get('search')
        category_id = self.request.query_params.get('category_id')
        
        if search:
            qs = qs.filter(name__icontains=search)
        
        if category_id:
            qs = qs.filter(category_id=category_id)
        
        return ItemSubCategoryListSerializer(qs, many=True).data
    
    @transaction.atomic
    def create_subcategory(self, payload: dict):
        """Create a new item sub-category"""
        serializer = ItemSubCategoryCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        
        # Audit log
        self.audit_logger.log_action(
            request=self.request,
            action='CREATE',
            instance=instance
        )
        
        return ItemSubCategoryListSerializer(instance).data
    
    @transaction.atomic
    def update_subcategory(self, subcategory: ItemSubCategory, payload: dict, partial: bool = False):
        """Update an item sub-category"""
        serializer = ItemSubCategoryUpdateSerializer(
            subcategory, data=payload, partial=partial
        )
        
        if not serializer.is_valid():
            errors = serializer.errors
            first_error = next(iter(errors.values()))[0] if errors else "Validation failed"
            return False, str(first_error), None
        
        instance = serializer.save()
        
        # Audit log
        self.audit_logger.log_action(
            request=self.request,
            action='UPDATE',
            instance=instance
        )
        
        return True, f"Sub-category '{instance.name}' updated successfully.", ItemSubCategoryListSerializer(instance).data
    
    @transaction.atomic
    def delete_subcategory(self, subcategory: ItemSubCategory):
        """Delete a sub-category if not in use"""
        # Check if sub-category has items
        if Item.objects.filter(sub_category=subcategory).exists():
            return False, f"Cannot delete sub-category '{subcategory.name}'. It has associated items."
        
        subcategory_name = subcategory.name
        
        # Audit log before deletion
        self.audit_logger.log_action(
            request=self.request,
            action='DELETE',
            instance=subcategory
        )
        
        subcategory.delete()
        return True, f"Sub-category '{subcategory_name}' deleted successfully."
    
    def get_item_queryset(self):
        """Get optimized queryset for items"""
        return Item.objects.select_related(
            'company', 'sub_category', 'sub_category__category',
            'base_uom', 'purchase_uom', 'sale_uom'
        )
    
    def get_items(self, company):
        """Get all items for a company with optional filters"""
        qs = self.get_item_queryset().filter(company=company)
        
        # Optional filters
        search = self.request.query_params.get('search')
        category_id = self.request.query_params.get('category_id')
        sub_category_id = self.request.query_params.get('sub_category_id')
        is_active = self.request.query_params.get('is_active')
        is_stock_item = self.request.query_params.get('is_stock_item')
        is_service = self.request.query_params.get('is_service')
        is_producible = self.request.query_params.get('is_producible')
        is_tool = self.request.query_params.get('is_tool')
        
        if search:
            qs = qs.filter(
                Q(name__icontains=search) |
                Q(sku__icontains=search)
            )
        
        if category_id:
            qs = qs.filter(sub_category__category_id=category_id)
        
        if sub_category_id:
            qs = qs.filter(sub_category_id=sub_category_id)
        
        if is_active is not None:
            is_active_bool = is_active.lower() in ['true', '1', 'yes']
            qs = qs.filter(is_active=is_active_bool)
        
        if is_stock_item is not None:
            is_stock_bool = is_stock_item.lower() in ['true', '1', 'yes']
            qs = qs.filter(is_stock_item=is_stock_bool)
        
        if is_service is not None:
            is_service_bool = is_service.lower() in ['true', '1', 'yes']
            qs = qs.filter(is_service=is_service_bool)
        
        if is_producible is not None:
            is_producible_bool = is_producible.lower() in ['true', '1', 'yes']
            qs = qs.filter(is_producible=is_producible_bool)
        
        if is_tool is not None:
            is_tool_bool = is_tool.lower() in ['true', '1', 'yes']
            qs = qs.filter(is_tool=is_tool_bool)
        
        # Sorting
        sort_by = self.request.query_params.get('sort_by', '-id')
        qs = qs.order_by(sort_by)
        
        return ItemListSerializer(qs, many=True).data
    
    def get_item_detail(self, item: Item):
        """Get detailed item information"""
        return ItemDetailSerializer(item).data
    
    @transaction.atomic
    def create_item(self, payload: dict):
        """Create a new item"""
        serializer = ItemCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        
        # Audit log
        self.audit_logger.log_action(
            request=self.request,
            action='CREATE',
            instance=instance
        )
        
        return ItemDetailSerializer(instance).data
    
    @transaction.atomic
    def update_item(self, item: Item, payload: dict, partial: bool = False):
        """Update an item"""
        serializer = ItemUpdateSerializer(
            item, data=payload, partial=partial
        )
        
        if not serializer.is_valid():
            errors = serializer.errors
            first_error = next(iter(errors.values()))[0] if errors else "Validation failed"
            return False, str(first_error), None
        
        instance = serializer.save()
        
        # Audit log
        self.audit_logger.log_action(
            request=self.request,
            action='UPDATE',
            instance=instance
        )
        
        return True, f"Item '{instance.name}' updated successfully.", ItemDetailSerializer(instance).data
    
    @transaction.atomic
    def delete_item(self, item: Item):
        """Delete an item (soft delete by marking as inactive)"""
        # Instead of hard delete, we mark as inactive
        item.is_active = False
        item.save()
        
        # Audit log
        self.audit_logger.log_action(
            request=self.request,
            action='UPDATE',
            instance=item,
            operation="Item Deactivation (Soft Delete)"
        )
        
        return True, f"Item '{item.name}' deactivated successfully."
    
    @transaction.atomic
    def toggle_item_status(self, item: Item):
        """Toggle item active status"""
        item.is_active = not item.is_active
        item.save()
        
        # Audit log
        self.audit_logger.log_action(
            request=self.request,
            action='UPDATE',
            instance=item,
            operation="Status Toggle"
        )
        
        status = "activated" if item.is_active else "deactivated"
        return True, f"Item '{item.name}' {status} successfully."
    
    @transaction.atomic
    def bulk_activate_items(self, item_ids: list):
        """Bulk activate items"""
        company = self._get_company()
        items = Item.objects.filter(id__in=item_ids, company=company)
        
        if not items.exists():
            return False, "No items found to activate."
        
        count = items.update(is_active=True)
        
        # Audit log for each item
        for item in items:
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=item,
                operation="Bulk Activation"
            )
        
        return True, f"{count} item(s) activated successfully."
    
    @transaction.atomic
    def bulk_deactivate_items(self, item_ids: list):
        """Bulk deactivate items"""
        company = self._get_company()
        items = Item.objects.filter(id__in=item_ids, company=company)
        
        if not items.exists():
            return False, "No items found to deactivate."
        
        count = items.update(is_active=False)
        
        # Audit log for each item
        for item in items:
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=item,
                operation="Bulk Deactivation"
            )
        
        return True, f"{count} item(s) deactivated successfully."
    
    @transaction.atomic
    def clone_item(self, item: Item, new_sku: str, new_name: str = None):
        """Clone an existing item with new SKU"""
        company = self._get_company()
        
        # Check if new SKU already exists
        if Item.objects.filter(company=company, sku__iexact=new_sku).exists():
            return False, f"Item with SKU '{new_sku}' already exists.", None
        
        # Create cloned item
        cloned_item = Item.objects.create(
            sku=new_sku.upper(),
            company=item.company,
            sub_category=item.sub_category,
            name=new_name or f"{item.name} (Copy)",
            base_uom=item.base_uom,
            purchase_uom=item.purchase_uom,
            sale_uom=item.sale_uom,
            is_stock_item=item.is_stock_item,
            is_service=item.is_service,
            is_producible=item.is_producible,
            is_tool=item.is_tool,
            min_stock_level=item.min_stock_level,
            reorder_qty=item.reorder_qty,
            is_batch_tracked=item.is_batch_tracked,
            is_serial_tracked=item.is_serial_tracked,
            is_active=True
        )
        
        # Audit log
        self.audit_logger.log_action(
            request=self.request,
            action='CREATE',
            instance=cloned_item,
            operation=f"Cloned from Item: {item.sku}"
        )
        
        return True, f"Item cloned successfully as '{cloned_item.sku}'.", ItemDetailSerializer(cloned_item).data

    def get_low_stock_items(self, company):
        """Get items below minimum stock level"""
        # This is a placeholder - actual stock tracking would come from inventory transactions
        # For now, we return items with min_stock_level > 0
        qs = self.get_item_queryset().filter(
            company=company,
            is_stock_item=True,
            is_active=True,
            min_stock_level__gt=0
        )
        
        return ItemListSerializer(qs, many=True).data
    
    def get_category_summary(self, company):
        """Get summary statistics by category"""
        categories = ItemCategory.objects.filter(company=company).annotate(
            total_items=Count('subcategories__items'),
            active_items=Count(
                'subcategories__items',
                filter=Q(subcategories__items__is_active=True)
            ),
            stock_items=Count(
                'subcategories__items',
                filter=Q(subcategories__items__is_stock_item=True)
            ),
            service_items=Count(
                'subcategories__items',
                filter=Q(subcategories__items__is_service=True)
            )
        ).order_by('-total_items')
        
        return [{
            'category_id': str(cat.id),
            'category_code': cat.code,
            'category_name': cat.name,
            'total_items': cat.total_items,
            'active_items': cat.active_items,
            'stock_items': cat.stock_items,
            'service_items': cat.service_items,
        } for cat in categories]
    
    def get_item_type_distribution(self, company):
        """Get distribution of items by type"""
        items = Item.objects.filter(company=company, is_active=True)
        
        return {
            'total_items': items.count(),
            'stock_items': items.filter(is_stock_item=True).count(),
            'service_items': items.filter(is_service=True).count(),
            'producible_items': items.filter(is_producible=True).count(),
            'tool_items': items.filter(is_tool=True).count(),
        }
