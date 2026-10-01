from django.db import transaction
from django.db.models import Count, Q, Prefetch, Sum, F, Case, When, DecimalField, Value
from django.core.exceptions import ValidationError
from decimal import Decimal
import logging

from audit.mixins import AuditLogMixin
from ...models import (
    UnitOfMeasure, UoMConversion, ItemCategory, ItemSubCategory, Item,
    ItemSupplier, Batch, SerialNumber,ValuationMethods,ConversionType,VariableType,OperatorType,AllowedFunctionType
)
from accounting.tax_management.models import TaxCode
from inventory_management.warehouse_management.models import Warehouse
from accounting.models import Account,CompanyAccountingConfig
from supplier_management.models import Supplier
from ..serializers import (
    UnitOfMeasureListSerializer, UnitOfMeasureCreateSerializer, UnitOfMeasureUpdateSerializer,
    UoMConversionListSerializer, UoMConversionCreateSerializer, UoMConversionUpdateSerializer,
    ItemCategoryListSerializer, ItemCategoryCreateSerializer, ItemCategoryUpdateSerializer,
    ItemSubCategoryListSerializer, ItemSubCategoryCreateSerializer, ItemSubCategoryUpdateSerializer,
    ItemListSerializer, ItemDetailSerializer, ItemCreateSerializer, ItemUpdateSerializer,
    ItemSupplierListSerializer, ItemSupplierCreateSerializer, ItemSupplierUpdateSerializer,
    BatchListSerializer, BatchCreateSerializer, BatchUpdateSerializer,
    SerialNumberListSerializer, SerialNumberCreateSerializer, SerialNumberUpdateSerializer,
    UnitOfMeasureDetailSerializer, UoMConversionDetailSerializer,
    ItemCategoryDetailSerializer,ItemSubCategoryDetailSerializer
)
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.system_manager_utils import SystemManager
from django.db.models import Q
from snapshot.serializers import CompanyModelSnapshotListSerializer
logger = logging.getLogger(__name__)

class InventoryUtils:
    """Utility class for inventory operations"""
    
    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_access_service_utils = UserAccessServiceUtils(request)
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()

    
    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)
    
    def _item_category_utility_information(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')
            information['valuation_method'] = dict(ValuationMethods.choices)
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                config = CompanyAccountingConfig.objects.filter(company__id=company_id).first()
                if config:
                    if config.coa_type == 'SINGLE':
                        information['accounts'] = list(Account.objects.filter(company__id=company_id,coa_entity_type='').values('id','code','name'))
                    else:
                        information['accounts'] = list(Account.objects.filter(company__id=company_id).values('id','code','name'))
                else:
                    information['accounts'] = [{'id':'-1','code':'N/A','name':'No Accounting Configuration Set'}]

                information['item_categories'] = list(ItemCategory.objects.filter(company__id=company_id).values('id','code','name'))
                information['item_sub_categories'] = list(ItemSubCategory.objects.filter(category__company__id=company_id).values('id','name','code'))
            return information
        except Exception:
            raise
    

    def _get_company(self):
        """Get user's company from request"""
        company = self.user_access_service_utils.get_user_company()[0]
        if not company:
            raise ValidationError("User company not found.")
        return company

    def _uom_utility_information(self):
        try:
            information = {}
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            return information
        except Exception:
            raise

    def _uom_conversion_utility_information(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')
            information['conversion_type'] = dict(ConversionType.choices)
            information['variable_types'] = dict(VariableType.choices)
            information['operator_types'] = dict(OperatorType.choices)
            information['allowed_functions'] = dict(AllowedFunctionType.choices)
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies, many=True).data
            if company_id:
                information['uom'] = list(UnitOfMeasure.objects.filter(company__id=company_id).values('id', 'name', 'symbol'))
            return information
        except Exception:
            raise
    
    def get_uoms(self):
        """Get all UOMs for a company with optional filters"""
        
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        qs = UnitOfMeasure.objects.select_related('company').filter(company__id=company_id).order_by('name')
        # Optional filters
        search = self.request.query_params.get('search')
        if search:
            qs = qs.filter(
                Q(name__icontains=search) |
                Q(symbol__icontains=search)
            )

        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        serializer = UnitOfMeasureListSerializer(page, many=True)
        data = paginator.get_paginated_response(serializer.data)
        return data
    
    @transaction.atomic
    def create_uom(self, payload: dict):
        """Create a new unit of measure"""
        SystemManager._check_user_company_permission(self.user_companies,self.request.data['company'])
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
        SystemManager._check_user_company_permission(self.user_companies,uom.company.id)
        previous_data = UnitOfMeasureDetailSerializer(uom).data
        serializer = UnitOfMeasureUpdateSerializer(
            uom, data=payload, partial=partial
        )
        
        if not serializer.is_valid():
            errors = serializer.errors
            first_error = next(iter(errors.values()))[0] if errors else "Validation failed"
            return False, str(first_error), None
        
        instance = serializer.save()
        changed_data = UnitOfMeasureDetailSerializer(instance).data
        changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
        # Audit log
        self.audit_logger.log_action(
            request=self.request,
            action='UPDATE',
            instance=instance,
            changes=changes
        )
        
        return True, f"Unit of measure '{instance.name}' updated successfully.", UnitOfMeasureListSerializer(instance).data
    
    @transaction.atomic
    def delete_uom(self, uom: UnitOfMeasure):
        """Delete a unit of measure if not in use"""
        # Check if UOM is in use
        SystemManager._check_user_company_permission(self.user_companies,uom.company.id)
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
    
    def get_categories(self):
        """Get all categories for a company with optional filters"""
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        qs = ItemCategory.objects.select_related(
                'company', 'parent', 'inventory_account', 'cogs_account', 'adjustment_account'
            ).filter(company__id=company_id).annotate(
                children_count=Count('children_item_category',distinct=True),
                subcategory_count=Count('subcategories', distinct=True),
            ).order_by('-category_priority')
        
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

        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        serializer = ItemCategoryListSerializer(page, many=True)
        data = paginator.get_paginated_response(serializer.data)
        return data
    
    @transaction.atomic
    def create_category(self, payload: dict):
        """Create a new item category"""
        SystemManager._check_user_company_permission(self.user_companies,self.request.data['company'])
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
        previous_data = ItemCategoryDetailSerializer(category).data
        SystemManager._check_user_company_permission(self.user_companies,category.company.id)
        serializer = ItemCategoryUpdateSerializer(
            category, data=payload, partial=partial
        )
        
        if not serializer.is_valid():
            errors = serializer.errors
            first_error = next(iter(errors.values()))[0] if errors else "Validation failed"
            return False, str(first_error), None
        
        instance = serializer.save()
        changed_data = ItemCategoryDetailSerializer(instance).data
        changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
        
        # Audit log
        self.audit_logger.log_action(
            request=self.request,
            action='UPDATE',
            instance=instance,
            changes=changes
        )
        
        return True, f"Category '{instance.name}' updated successfully.", ItemCategoryListSerializer(instance).data
    
    @transaction.atomic
    def delete_category(self, category: ItemCategory):
        """Delete a category if not in use"""
        # Check if category has sub-categories
        SystemManager._check_user_company_permission(self.user_companies,category.company.id)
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
        SystemManager._check_user_company_permission(self.user_companies,category.company.id)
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
    
    def _item_sub_category_utility_information(self):
        try:
            informations = {}
            company_id = self.request.query_params.get('company_id')
            informations['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                informations['item_categories'] = list(ItemCategory.objects.filter(company__id=company_id).values('id','code','name'))
                informations['item_sub_categories'] = list(ItemSubCategory.objects.filter(category__company__id=company_id).values('id','name'))
            return informations
        except Exception:
            raise


    def get_subcategories(self):
        """Get all sub-categories for a company with optional filters"""
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        qs =ItemSubCategory.objects.select_related(
            'category', 'category__company').filter(category__company__id=company_id).annotate(
            item_count=Count('items', distinct=True))
        
        # Optional filters
        search = self.request.query_params.get('search')
        category_id = self.request.query_params.get('category_id')
        if search:
            qs = qs.filter(Q(name__icontains=search)|
                           Q(code__icontains=search))
        if category_id:
            qs = qs.filter(category__id=category_id)

        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        serializer = ItemSubCategoryListSerializer(page, many=True)
        data = paginator.get_paginated_response(serializer.data)
        return data
    
    @transaction.atomic
    def create_subcategory(self, payload: dict):
        """Create a new item sub-category"""
        SystemManager._check_user_company_permission(self.user_companies,self.user_company.id)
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
        SystemManager._check_user_company_permission(self.user_companies,subcategory.category.company.id)
        previous_data = ItemSubCategoryDetailSerializer(subcategory).data
        serializer = ItemSubCategoryUpdateSerializer(
            subcategory, data=payload, partial=partial
        )
        
        if not serializer.is_valid():
            errors = serializer.errors
            first_error = next(iter(errors.values()))[0] if errors else "Validation failed"
            return False, str(first_error), None
        
        instance = serializer.save()
        changed_data = ItemSubCategoryDetailSerializer(instance).data
        changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
        # Audit log
        self.audit_logger.log_action(
            request=self.request,
            action='UPDATE',
            instance=instance,
            changes=changes
        )
        
        return True, f"Sub-category '{instance.name}' updated successfully.", ItemSubCategoryListSerializer(instance).data
    
    @transaction.atomic
    def delete_subcategory(self, subcategory: ItemSubCategory):
        """Delete a sub-category if not in use"""
        # Check if sub-category has items
        SystemManager._check_user_company_permission(self.user_companies,subcategory.category.company.id)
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
    
    def _item_utility_information(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')
            category_id = self.request.query_params.get('category_id')
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                information['valuation_method'] = dict(ValuationMethods.choices)
                information['categories'] = list(ItemCategory.objects.filter(company__id=company_id).values('id','name','code'))
                if category_id:
                    information['sub_categories'] = list(ItemSubCategory.objects.filter(category__company__id=company_id,
                                                                                        category__id=category_id).values('id','name'))
                information['uom'] = list(UnitOfMeasure.objects.filter(company__id=company_id).values('id','name','symbol'))
                information['taxe_codes'] = list(TaxCode.objects.filter(company__id=company_id).values('id','code','name'))
                information['warehouse'] = list(Warehouse.objects.filter(project__project_type__company__id=company_id).values('id','code','name'))
                information['supplier'] = list(Supplier.objects.filter(company__id=company_id).values('id','supplier_name'))
            return information
        except Exception:
            raise
    
    def get_items(self):

        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        qs = Item.objects.select_related(
            'company', 'sub_category', 'sub_category__category',
            'base_uom', 'purchase_uom', 'sale_uom'
        ).filter(company__id=company_id)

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

        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        serializer = ItemListSerializer(page, many=True)
        data = paginator.get_paginated_response(serializer.data)
        return data
    

    # ── Lookups for Nexora AI ────────────────────────────────────────────────
    #
    # `get_items` already searches and already scopes, so why these two?
    #
    # Shape and weight. `get_items` returns a paginated `ItemListSerializer`
    # payload built for a table — dozens of fields per row, category objects,
    # every UoM expanded. The assistant needs the four fields it takes to turn
    # "cement" into a `BOQBudgetingLine.boq_item`, and every other byte is
    # context window it pays for on a metered model. These also tighten the
    # company check: `get_items` trusts `company_id` from the query string,
    # while these run it past `_check_user_company_permission` first.

    def search_items(self):
        """Compact name/SKU search, for resolving a material to a real Item.

        `BOQBudgetingLine.boq_item` is a hard FK and the bulk spec resolves it
        by **exact SKU** (`_lookups.item_map`), so something has to turn the
        words in a BOQ line — "cement", "20mm stone chips" — into a SKU. This
        is that something, and it deliberately returns *candidates* rather than
        a best guess: picking between two plausible items is the caller's
        decision to put to a human, not ours to make silently.
        """
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        SystemManager._check_user_company_permission(self.user_companies, company_id)

        term = (self.request.query_params.get('q') or '').strip()
        try:
            limit = int(self.request.query_params.get('limit') or 25)
        except (TypeError, ValueError):
            limit = 25
        limit = max(1, min(limit, 100))

        qs = Item.objects.select_related('base_uom', 'sub_category').filter(
            company__id=company_id, is_active=True,
        )
        if term:
            qs = qs.filter(Q(name__icontains=term) | Q(sku__icontains=term))

        rows = [
            {
                # The id is what `update-item` takes; the SKU is what a budget
                # row carries. A caller holding one could not get the other.
                'id': str(item.id),
                'sku': item.sku,
                'name': item.name,
                'base_uom': item.base_uom.symbol if item.base_uom else None,
                'sub_category': item.sub_category.name if item.sub_category else None,
                'is_service': item.is_service,
            }
            # +1 so the caller can tell "these are all of them" from "these are
            # the first 25 of more", which decides whether it asks the user to
            # narrow the term or shows the list as a closed set of choices.
            for item in qs.order_by('name')[:limit + 1]
        ]
        return {
            'count': len(rows[:limit]),
            'truncated': len(rows) > limit,
            'results': rows[:limit],
        }

    def item_rate_history(self, sku):
        """What this company has actually paid for an item.

        The point of the endpoint, and the reason it is three queries rather
        than one: a budget rate that came from this company's own purchase
        history can be defended in a review meeting, and one the assistant
        recalled from training data cannot. Each entry carries where it came
        from and when, so the caller can say so on the card.

        Returns entries in preference order but does **not** choose between
        them — the caller decides, and shows its working.
        """
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        SystemManager._check_user_company_permission(self.user_companies, company_id)

        try:
            item = Item.objects.select_related('base_uom').get(
                company__id=company_id, sku=sku,
            )
        except Item.DoesNotExist:
            raise ValidationError(f'No item with SKU "{sku}" in this company.')

        entries = []

        # `updated_at`, not a purchase date: ItemSupplier has no date field for
        # the price itself, so the honest answer to "as of when?" is "when this
        # supplier row was last touched". Preferred suppliers first, because a
        # preferred supplier's price is the one this company would actually pay.
        supplier_rows = (
            ItemSupplier.objects
            .select_related('supplier')
            .filter(item=item, last_purchase_price__isnull=False)
            .order_by('-is_preferred', '-updated_at')[:3]
        )
        for row in supplier_rows:
            supplier = getattr(row, 'supplier', None)
            entries.append({
                'source': 'last_purchase_price',
                'rate': str(row.last_purchase_price),
                'as_of': row.updated_at.date().isoformat() if row.updated_at else None,
                'label': (f'Last purchase from {supplier.supplier_name}'
                          if supplier else 'Last purchase price'),
                'preferred_supplier': row.is_preferred,
            })

        # Imported here, not at module scope. `project_management` imports
        # `inventory_management.models` (BOQHeaderLineItem.unit, and
        # BOQBudgetingLine.boq_item is an Item), so a module-level import would
        # point the dependency both ways and break app loading.
        from project_management.budgeting_and_estimation.models import BOQBudgetingLine

        approved = (
            BOQBudgetingLine.objects
            .filter(boq_item=item, boq_budgeting_header__status='approved')
            .order_by('-created_at')[:3]
        )
        for line in approved:
            entries.append({
                'source': 'approved_budget',
                'rate': str(line.planned_rate),
                'as_of': line.created_at.date().isoformat() if line.created_at else None,
                'label': 'Rate in an approved budget',
            })

        return {
            'sku': item.sku,
            'name': item.name,
            'base_uom': item.base_uom.symbol if item.base_uom else None,
            'entries': entries,
        }

    def get_item_detail(self, item: Item):
        """Get detailed item information"""
        SystemManager._check_user_company_permission(self.user_companies,item.company.id)
        return ItemDetailSerializer(item).data
    
    @transaction.atomic
    def create_item(self, payload: dict):
        """Create a new item"""
        SystemManager._check_user_company_permission(self.user_companies,payload.get('company'))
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
        SystemManager._check_user_company_permission(self.user_companies,item.company.id)
        previous_data = ItemDetailSerializer(item).data
        serializer = ItemUpdateSerializer(
            item, data=payload, partial=partial
        )
        
        if not serializer.is_valid():
            errors = serializer.errors
            first_error = next(iter(errors.values()))[0] if errors else "Validation failed"
            return False, str(first_error), None
        
        instance = serializer.save()
        changed_data = ItemDetailSerializer(instance).data
        changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
        
        # Audit log
        self.audit_logger.log_action(
            request=self.request,
            action='UPDATE',
            instance=instance,
            changes=changes
        )
        
        return True, f"Item '{instance.name}' updated successfully.", ItemDetailSerializer(instance).data
    
    @transaction.atomic
    def delete_item(self, item: Item):
        SystemManager._check_user_company_permission(self.user_companies,item.company.id)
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
        SystemManager._check_user_company_permission(self.user_companies,item.company.id)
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
        items = Item.objects.filter(id__in=item_ids)
        if not items.exists():
            return False, "No items found to activate."
        SystemManager._check_user_company_permission(self.user_companies,items.first().company.id)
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
        SystemManager._check_user_company_permission(self.user_companies,items.first().company.id)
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
    def clone_item(self, item: Item, new_name: str = None):
        """Clone an existing item. The SKU is auto-generated (next sequence under the same sub-category)."""
        SystemManager._check_user_company_permission(self.user_companies,item.company.id)

        # Create cloned item — leave `sku` blank so Item.save()/generate_sku() assigns the next code
        cloned_item = Item.objects.create(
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
            # Enriched catalogue attributes
            description=item.description,
            specification=item.specification,
            brand=item.brand,
            manufacturer=item.manufacturer,
            weight=item.weight,
            weight_uom=item.weight_uom,
            length=item.length,
            width=item.width,
            height=item.height,
            hs_code=item.hs_code,
            default_tax_code=item.default_tax_code,
            image_url=item.image_url,
            default_warehouse=item.default_warehouse,
            valuation_method_override=item.valuation_method_override,
            # barcode intentionally not copied (must stay unique per item)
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

    def _low_stock_rows(self):
        """
        Build live low-stock rows by comparing each stock item's total AVAILABLE
        on-hand quantity (summed across warehouses) against its min_stock_level.

        Returns a list of dicts for items at/below their reorder threshold.
        Reads WarehouseStockBalance (AVAILABLE only) — no stock mutation.
        """
        from inventory_management.stock_management.models import WarehouseStockBalance, StockStatus

        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")

        qs = Item.objects.select_related(
            'company', 'sub_category', 'sub_category__category',
            'base_uom', 'purchase_uom', 'sale_uom'
        ).filter(
            company__id=company_id,
            is_stock_item=True,
            is_active=True,
            min_stock_level__gt=0,
        )

        # Sum AVAILABLE on-hand per item across all warehouses.
        available_map = {
            row['item_id']: row['available_qty']
            for row in WarehouseStockBalance.objects.filter(
                company__id=company_id, stock_status=StockStatus.AVAILABLE
            ).values('item_id').annotate(available_qty=Sum('quantity'))
        }

        rows = []
        for item in qs:
            available = available_map.get(item.id, Decimal('0'))
            if available <= item.min_stock_level:
                shortfall = item.min_stock_level - available
                suggested = item.reorder_qty if item.reorder_qty and item.reorder_qty > 0 else shortfall
                rows.append({
                    'item_id': str(item.id),
                    'sku': item.sku,
                    'name': item.name,
                    'category_name': item.sub_category.category.name,
                    'sub_category_name': item.sub_category.name,
                    'base_uom_symbol': item.base_uom.symbol,
                    'available_qty': available,
                    'min_stock_level': item.min_stock_level,
                    'reorder_qty': item.reorder_qty,
                    'shortfall': shortfall,
                    'suggested_order_qty': suggested,
                })
        return rows
    
    def get_analytics_util(self):
        try:
            information = {}
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            return information
        except Exception:
            raise

    def get_low_stock_items(self):
        """Get stock items at/below their minimum level (live AVAILABLE balances)."""
        return self._low_stock_rows()

    def get_reorder_suggestions(self):
        """Low-stock items with a positive suggested order quantity (reorder report)."""
        return [r for r in self._low_stock_rows() if r['suggested_order_qty'] > 0]

    def convert_qty(self, from_uom, to_uom, qty, item=None):
        """
        Convert a quantity from one UoM to another using a company-scoped
        UoMConversion (FACTOR or FORMULA mode). Same unit → qty unchanged.

        A forward row (from_uom → to_uom) is applied directly; a row defined in
        the opposite direction (to_uom → from_uom) is applied in reverse
        (exact division for FACTOR, or its `inverse_formula` for FORMULA). When
        the conversion references item attributes, pass the `item`.

        Defined for downstream consumers (GRN/issue); not yet wired into them.
        Raises ValidationError when no usable conversion exists.
        """
        qty = Decimal(str(qty))
        if from_uom == to_uom:
            return qty

        conv = UoMConversion.objects.filter(
            from_uom=from_uom, to_uom=to_uom, is_active=True
        ).first()
        if conv:
            return conv.apply(qty, item=item)

        # A conversion defined in the opposite direction — apply it in reverse.
        reverse = UoMConversion.objects.filter(
            from_uom=to_uom, to_uom=from_uom, is_active=True
        ).first()
        if reverse:
            return reverse.apply_inverse(qty, item=item)

        raise ValidationError(
            f"No UoM conversion defined from '{from_uom}' to '{to_uom}'."
        )
    
    def get_category_summary(self):
        """Get summary statistics by category"""
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        
        categories = ItemCategory.objects.filter(company__id=company_id).annotate(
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
    
    def get_item_type_distribution(self):
        """Get distribution of items by type"""
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        items = Item.objects.filter(company__id=company_id, is_active=True)

        return {
            'total_items': items.count(),
            'stock_items': items.filter(is_stock_item=True).count(),
            'service_items': items.filter(is_service=True).count(),
            'producible_items': items.filter(is_producible=True).count(),
            'tool_items': items.filter(is_tool=True).count(),
        }

    # ========================================================================
    # UOM CONVERSION
    # ========================================================================

    def get_uom_conversions(self):
        """List UoM conversions for a company with optional from/to filters."""
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        qs = UoMConversion.objects.select_related(
            'company', 'from_uom', 'to_uom'
        ).filter(company__id=company_id)

        from_uom = self.request.query_params.get('from_uom')
        to_uom = self.request.query_params.get('to_uom')
        if from_uom:
            qs = qs.filter(from_uom_id=from_uom)
        if to_uom:
            qs = qs.filter(to_uom_id=to_uom)

        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        serializer = UoMConversionListSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)

    @transaction.atomic
    def create_uom_conversion(self, payload: dict):
        """Create a UoM conversion."""
        SystemManager._check_user_company_permission(self.user_companies, payload.get('company'))
        serializer = UoMConversionCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()

        self.audit_logger.log_action(
            request=self.request, action='CREATE', instance=instance
        )
        return UoMConversionListSerializer(instance).data

    @transaction.atomic
    def update_uom_conversion(self, conversion: UoMConversion, payload: dict, partial: bool = False):
        """Update a UoM conversion."""
        SystemManager._check_user_company_permission(self.user_companies, conversion.company.id)
        previous_data = UoMConversionDetailSerializer(conversion).data
        serializer = UoMConversionUpdateSerializer(conversion, data=payload, partial=partial)
        if not serializer.is_valid():
            errors = serializer.errors
            first_error = next(iter(errors.values()))[0] if errors else "Validation failed"
            return False, str(first_error), None

        instance = serializer.save()
        changed_data = UoMConversionDetailSerializer(instance).data
        changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
        self.audit_logger.log_action(
            request=self.request, action='UPDATE', instance=instance,
            changes=changes
        )
        return True, "UoM conversion updated successfully.", UoMConversionListSerializer(instance).data

    @transaction.atomic
    def delete_uom_conversion(self, conversion: UoMConversion):
        """Delete a UoM conversion."""
        SystemManager._check_user_company_permission(self.user_companies, conversion.company.id)
        label = str(conversion)
        self.audit_logger.log_action(
            request=self.request, action='DELETE', instance=conversion
        )
        conversion.delete()
        return True, f"UoM conversion '{label}' deleted successfully."

    # ========================================================================
    # ITEM SUPPLIERS
    # ========================================================================

    def get_item_suppliers(self, item: Item):
        """List the suppliers linked to an item."""
        search = self.request.query_params.get('search')
        SystemManager._check_user_company_permission(self.user_companies,item.company.id)
        qs = ItemSupplier.objects.select_related('supplier', 'item').filter(item=item)

        if search:
            qs = qs.filter(Q(item__name__icontains=search)|
                           Q(item__sku__icontains=search)|
                           Q(supplier__supplier_name__icontains=search))
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        serializer = ItemSupplierListSerializer(page, many=True)
        data = paginator.get_paginated_response(serializer.data)
        return data

    @transaction.atomic
    def add_item_supplier(self, payload: dict,item: Item):
        """Link a supplier to an item. If marked preferred, demote the others."""
        SystemManager._check_user_company_permission(self.user_companies,item.company.id)
        serializer = ItemSupplierCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()

        if instance.is_preferred:
            ItemSupplier.objects.filter(item=instance.item).exclude(
                id=instance.id
            ).update(is_preferred=False)

        self.audit_logger.log_action(
            request=self.request, action='CREATE', instance=instance,
            operation="Linked Supplier to Item"
        )
        return ItemSupplierListSerializer(instance).data

    @transaction.atomic
    def update_item_supplier(self, link: ItemSupplier, payload: dict, partial: bool = False):
        """Update an item-supplier link."""
        SystemManager._check_user_company_permission(self.user_companies,link.item.company.id)
        serializer = ItemSupplierUpdateSerializer(link, data=payload, partial=partial)
        if not serializer.is_valid():
            errors = serializer.errors
            first_error = next(iter(errors.values()))[0] if errors else "Validation failed"
            return False, str(first_error), None

        instance = serializer.save()

        if instance.is_preferred:
            ItemSupplier.objects.filter(item=instance.item).exclude(
                id=instance.id
            ).update(is_preferred=False)

        self.audit_logger.log_action(
            request=self.request, action='UPDATE', instance=instance,
            operation="Updated Item Supplier"
        )
        return True, "Item supplier updated successfully.", ItemSupplierListSerializer(instance).data

    @transaction.atomic
    def set_preferred_supplier(self, link: ItemSupplier):
        """Mark one item-supplier link as preferred, demoting the rest."""
        SystemManager._check_user_company_permission(self.user_companies,link.item.company.id)
        ItemSupplier.objects.filter(item=link.item).exclude(id=link.id).update(is_preferred=False)
        link.is_preferred = True
        link.save()

        self.audit_logger.log_action(
            request=self.request, action='UPDATE', instance=link,
            operation="Set Preferred Supplier"
        )
        return True, f"'{link.supplier.supplier_name}' set as preferred supplier.", ItemSupplierListSerializer(link).data

    @transaction.atomic
    def remove_item_supplier(self, link: ItemSupplier):
        """Unlink a supplier from an item."""
        SystemManager._check_user_company_permission(self.user_companies,link.item.company.id)
        label = str(link)
        self.audit_logger.log_action(
            request=self.request, action='DELETE', instance=link,
            operation="Unlinked Supplier from Item"
        )
        link.delete()
        return True, f"Supplier link '{label}' removed successfully."

    # ========================================================================
    # BATCH
    # ========================================================================

    def get_batch_utils(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                information['items'] = list(Item.objects.filter(company__id=company_id).values('id','sku','name'))
            return information
        except Exception:
            raise

    def get_batches(self):
        """List batches for a company with an optional item filter."""
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        
        qs = Batch.objects.select_related('item').filter(company__id=company_id)
        item_id = self.request.query_params.get('item_id')
        search = self.request.query_params.get('search')
        if item_id:
            qs = qs.filter(item_id=item_id)
        if search:
            qs = qs.filter(
                Q(item__sku__icontains=search)|
                Q(item__name__icontains=search)
            )

        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        serializer = BatchListSerializer(page, many=True)
        data = paginator.get_paginated_response(serializer.data)
        return data

    @transaction.atomic
    def create_batch(self, payload: dict):
        """Create a batch for a batch-tracked item."""
        serializer = BatchCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()

        self.audit_logger.log_action(
            request=self.request, action='CREATE', instance=instance
        )
        return BatchListSerializer(instance).data

    @transaction.atomic
    def update_batch(self, batch: Batch, payload: dict, partial: bool = False):
        """Update a batch."""
        serializer = BatchUpdateSerializer(batch, data=payload, partial=partial)
        if not serializer.is_valid():
            errors = serializer.errors
            first_error = next(iter(errors.values()))[0] if errors else "Validation failed"
            return False, str(first_error), None

        instance = serializer.save()
        self.audit_logger.log_action(
            request=self.request, action='UPDATE', instance=instance
        )
        return True, "Batch updated successfully.", BatchListSerializer(instance).data

    @transaction.atomic
    def delete_batch(self, batch: Batch):
        """Delete a batch."""
        label = str(batch)
        self.audit_logger.log_action(
            request=self.request, action='DELETE', instance=batch
        )
        batch.delete()
        return True, f"Batch '{label}' deleted successfully."

    # ========================================================================
    # SERIAL NUMBER
    # ========================================================================

    def get_serial_utils(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')
            information['status'] = dict(SerialNumber.SerialStatus.choices)
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                information['items'] = list(Item.objects.filter(company__id=company_id).values('id','sku','name'))
            return information
        except Exception:
            raise

    def get_serial_numbers(self):
        """List serial numbers for a company with optional item/status filters."""
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        qs = SerialNumber.objects.select_related('item').filter(company__id=company_id)
        item_id = self.request.query_params.get('item_id')
        status_filter = self.request.query_params.get('status')
        search = self.request.query_params.get('search')
        if item_id:
            qs = qs.filter(item_id=item_id)
        if status_filter:
            qs = qs.filter(status=status_filter)
        if search:
            qs = qs.filter(
                Q(status__icontains=search)|
                Q(item__sku__icontains=search)|
                Q(item__name__icontains=search)
            )

        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        serializer = SerialNumberListSerializer(page, many=True)
        data = paginator.get_paginated_response(serializer.data)
        return data

    @transaction.atomic
    def create_serial_number(self, payload: dict):
        """Create a serial number for a serial-tracked item."""
        serializer = SerialNumberCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()

        self.audit_logger.log_action(
            request=self.request, action='CREATE', instance=instance
        )
        return SerialNumberListSerializer(instance).data

    @transaction.atomic
    def update_serial_number(self, serial: SerialNumber, payload: dict, partial: bool = False):
        """Update a serial number."""
        serializer = SerialNumberUpdateSerializer(serial, data=payload, partial=partial)
        if not serializer.is_valid():
            errors = serializer.errors
            first_error = next(iter(errors.values()))[0] if errors else "Validation failed"
            return False, str(first_error), None

        instance = serializer.save()
        self.audit_logger.log_action(
            request=self.request, action='UPDATE', instance=instance
        )
        return True, "Serial number updated successfully.", SerialNumberListSerializer(instance).data

    @transaction.atomic
    def delete_serial_number(self, serial: SerialNumber):
        """Delete a serial number."""
        label = str(serial)
        self.audit_logger.log_action(
            request=self.request, action='DELETE', instance=serial
        )
        serial.delete()
        return True, f"Serial number '{label}' deleted successfully."
