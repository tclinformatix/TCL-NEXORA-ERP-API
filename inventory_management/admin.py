"""
Comprehensive Django Admin Configuration for Inventory Models
"""
from django.contrib import admin
from django.utils.html import format_html
from django.db.models import Count, Q
from django.urls import reverse
from django.utils.safestring import mark_safe
from .models import (
    UnitOfMeasure, UoMConversion, ItemCategory, ItemSubCategory, Item,
    ItemSupplier, Batch, SerialNumber,
)

import inventory_management.manage_material_recieve.admin  # GoodsReceiptNote, GRNLineItem
import inventory_management.stock_management.admin          # InventoryStockLedger, WarehouseStockBalance
import inventory_management.stock_transfer.admin            # StockTransfer, StockTransferLineItem


# ============================================================================
# UNIT OF MEASURE ADMIN
# ============================================================================

@admin.register(UnitOfMeasure)
class UnitOfMeasureAdmin(admin.ModelAdmin):
    """Admin configuration for Unit of Measure"""
    
    # List Display
    list_display = [
        'pk',
        'symbol',
        'name',
        'company_name',
        'items_count',
        'id_display',
    ]
    
    # List Filters
    list_filter = [
        'company',
    ]
    
    # Search
    search_fields = [
        'name',
        'symbol',
        'company__company_name',
    ]
    
    # Ordering
    ordering = ['symbol', 'name']
    
    # Read-only fields
    readonly_fields = [
        'id',
        'created_info',
        'usage_stats',
    ]
    
    # Fieldsets
    fieldsets = (
        ('Basic Information', {
            'fields': ('id', 'company', 'name', 'symbol')
        }),
        ('Usage Statistics', {
            'fields': ('usage_stats',),
            'classes': ('collapse',),
        }),
    )
    
    # Autocomplete
    autocomplete_fields = ['company']

    list_select_related = ['company']

    # Pagination
    list_per_page = 50

    # Custom Methods
    @admin.display(description='Company', ordering='company__company_name')
    def company_name(self, obj):
        """Display company name with link"""
        url = reverse('admin:snapshot_companymodelsnapshot_change', args=[obj.company.id])
        return format_html('<a href="{}">{}</a>', url, obj.company.company_name)
    
    @admin.display(description='Items Using')
    def items_count(self, obj):
        """Count of items using this UOM"""
        base_count = obj.base_uom.count()
        purchase_count = obj.purchase_uom.count()
        sale_count = obj.sale_uom.count()
        total = base_count + purchase_count + sale_count
        
        if total > 0:
            return format_html(
                '<span style="color: green; font-weight: bold;">{}</span>',
                total
            )
        return '-'
    
    @admin.display(description='UUID')
    def id_display(self, obj):
        """Display shortened UUID"""
        return format_html(
            '<code style="font-size: 10px;">{}</code>',
            str(obj.id)
        )
    
    def usage_stats(self, obj):
        """Detailed usage statistics"""
        base_count = obj.base_uom.count()
        purchase_count = obj.purchase_uom.count()
        sale_count = obj.sale_uom.count()
        
        html = f"""
        <div style="padding: 10px; background: #f8f9fa; border-radius: 5px;">
            <strong>Usage Statistics:</strong><br>
            • Base UOM: {base_count} items<br>
            • Purchase UOM: {purchase_count} items<br>
            • Sale UOM: {sale_count} items<br>
            <strong>Total: {base_count + purchase_count + sale_count} references</strong>
        </div>
        """
        return mark_safe(html)
    
    usage_stats.short_description = 'Usage Statistics'
    
    def created_info(self, obj):
        """Display creation info"""
        return format_html(
            '<strong>ID:</strong> {}<br><strong>Symbol:</strong> {}',
            obj.id,
            obj.symbol
        )


# ============================================================================
# UOM CONVERSION ADMIN
# ============================================================================

@admin.register(UoMConversion)
class UoMConversionAdmin(admin.ModelAdmin):
    list_display = [
        'conversion_display',
        'company_name',
        'conversion_type',
        'factor',
        'formula',
        'inverse_formula',
        'is_active',
        'created_at',
    ]
    list_filter = [
        'company',
        'conversion_type',
        'is_active',
    ]
    search_fields = [
        'from_uom__name',
        'from_uom__symbol',
        'to_uom__name',
        'to_uom__symbol',
        'company__company_name',
    ]
    list_editable = ['is_active']
    ordering = ['company', 'from_uom__symbol', 'to_uom__symbol']
    readonly_fields = ['id', 'created_at', 'updated_at']
    autocomplete_fields = ['company', 'from_uom', 'to_uom']
    list_select_related = ['company', 'from_uom', 'to_uom']
    list_per_page = 50

    fieldsets = (
        ('Conversion', {
            'fields': ('id', 'company', 'from_uom', 'to_uom', 'conversion_type'),
        }),
        ('Factor (FACTOR type)', {
            'fields': ('factor',),
        }),
        ('Formula (FORMULA type)', {
            'fields': ('formula', 'inverse_formula'),
            'classes': ('collapse',),
        }),
        ('Status', {
            'fields': ('is_active', 'created_at', 'updated_at'),
        }),
    )

    @admin.display(description='Conversion', ordering='from_uom__symbol')
    def conversion_display(self, obj):
        return format_html(
            '<strong>{}</strong> → <strong>{}</strong>',
            obj.from_uom.symbol,
            obj.to_uom.symbol,
        )

    @admin.display(description='Company', ordering='company__company_name')
    def company_name(self, obj):
        return obj.company.company_name


# ============================================================================
# ITEM CATEGORY ADMIN
# ============================================================================

class ItemSubCategoryInline(admin.TabularInline):
    """Inline for subcategories within category admin"""
    model = ItemSubCategory
    extra = 1
    fields = ['name', 'items_count']
    readonly_fields = ['items_count']
    
    def items_count(self, obj):
        """Count items in this subcategory"""
        if obj.pk:
            count = obj.items.count()
            return format_html(
                '<span style="color: {};">{} items</span>',
                'green' if count > 0 else 'gray',
                count
            )
        return '-'
    
    items_count.short_description = 'Items'


@admin.register(ItemCategory)
class ItemCategoryAdmin(admin.ModelAdmin):
    """Admin configuration for Item Category"""
    
    # List Display
    list_display = [
        'code',
        'name',
        'company_name',
        'parent_category',
        'valuation_method',
        'subcategories_count',
        'total_items_count',
        'priority_badge',
        'active_status',
        'is_active',
        'category_priority',


    ]
    
    # List Filters
    list_filter = [
        'company',
        'valuation_method',
        'is_active',
        'category_priority',
    ]
    
    # Search
    search_fields = [
        'code',
        'name',
        'company__company_name',
    ]
    
    # List Editable
    list_editable = [
        'is_active',
        'category_priority',
    ]
    
    # Ordering
    ordering = ['-category_priority', 'name']
    
    # Read-only fields
    readonly_fields = [
        'id',
        'hierarchy_display',
        'statistics_display',
    ]
    
    # Fieldsets
    fieldsets = (
        ('Basic Information', {
            'fields': ('id', 'code', 'company', 'name', 'parent')
        }),
        ('Hierarchy', {
            'fields': ('hierarchy_display',),
            'classes': ('collapse',),
        }),
        ('Accounting Configuration', {
            'fields': (
                'valuation_method',
                'inventory_account',
                'cogs_account',
                'adjustment_account',
                'wip_account',
                'direct_cost_account',
            ),
            'classes': ('collapse',),
        }),
        ('Settings', {
            'fields': ('category_priority', 'is_active')
        }),
        ('Statistics', {
            'fields': ('statistics_display',),
            'classes': ('collapse',),
        }),
    )
    
    # Autocomplete
    autocomplete_fields = [
        'company',
        'parent',
        'inventory_account',
        'cogs_account',
        'adjustment_account',
        'wip_account',
        'direct_cost_account',
    ]

    list_select_related = ['company', 'parent']

    # Inlines
    inlines = [ItemSubCategoryInline]
    
    # Pagination
    list_per_page = 50
    
    # Actions
    actions = [
        'activate_categories',
        'deactivate_categories',
        'set_valuation_weighted_avg',
        'set_valuation_fifo',
    ]
    
    # Custom Methods
    @admin.display(description='Company', ordering='company__company_name')
    def company_name(self, obj):
        """Display company name"""
        return obj.company.company_name
    
    @admin.display(description='Parent', ordering='parent__name')
    def parent_category(self, obj):
        """Display parent category with link"""
        if obj.parent:
            url = reverse('admin:inventory_management_itemcategory_change', args=[obj.parent.id])
            return format_html('<a href="{}">{}</a>', url, obj.parent.name)
        return format_html('<em style="color: gray;">Top Level</em>')
    
    @admin.display(description='Sub-Categories')
    def subcategories_count(self, obj):
        """Count of subcategories"""
        count = obj.subcategories.count()  # ✅ Fixed
        if count > 0:
            return format_html(
                '<span style="background: #4CAF50; color: white; padding: 2px 8px; '
                'border-radius: 10px; font-size: 11px;">{}</span>',
                count
            )
        return '-'
    
    @admin.display(description='Total Items')
    def total_items_count(self, obj):
        """Total items across all subcategories"""
        count = Item.objects.filter(sub_category__category=obj).count()
        if count > 0:
            return format_html(
                '<span style="color: #2196F3; font-weight: bold;">{}</span>',
                count
            )
        return '-'
    
    @admin.display(description='Priority', ordering='category_priority')
    def priority_badge(self, obj):
        """Display priority as colored badge"""
        if obj.category_priority >= 100:
            color = '#f44336'  # Red for high priority
        elif obj.category_priority >= 50:
            color = '#ff9800'  # Orange for medium
        else:
            color = '#4CAF50'  # Green for low
        
        return format_html(
            '<span style="background: {}; color: white; padding: 3px 10px; '
            'border-radius: 12px; font-weight: bold;">{}</span>',
            color,
            obj.category_priority
        )
    
    @admin.display(description='Status', boolean=True, ordering='is_active')
    def active_status(self, obj):
        """Display active status"""
        return obj.is_active
    
    def hierarchy_display(self, obj):
        """Display category hierarchy"""
        hierarchy = []
        current = obj
        
        # Build hierarchy path
        while current:
            hierarchy.insert(0, current.name)
            current = current.parent
        
        # Display children
        children = obj.children_item_category.all()
        
        html = f"""
        <div style="padding: 10px; background: #f8f9fa; border-radius: 5px;">
            <strong>Hierarchy Path:</strong><br>
            {' → '.join(hierarchy)}
            <br><br>
            <strong>Child Categories ({children.count()}):</strong><br>
        """
        
        if children:
            html += '<ul style="margin: 5px 0;">'
            for child in children:
                html += f'<li>{child.name} (Code: {child.code})</li>'
            html += '</ul>'
        else:
            html += '<em style="color: gray;">No child categories</em>'
        
        html += '</div>'
        return mark_safe(html)
    
    hierarchy_display.short_description = 'Category Hierarchy'
    
    def statistics_display(self, obj):
        """Display detailed statistics"""
        subcategories = obj.subcategories.count()
        total_items = Item.objects.filter(sub_category__category=obj).count()
        active_items = Item.objects.filter(
            sub_category__category=obj,
            is_active=True
        ).count()
        stock_items = Item.objects.filter(
            sub_category__category=obj,
            is_stock_item=True
        ).count()
        
        html = f"""
        <div style="padding: 10px; background: #e3f2fd; border-radius: 5px;">
            <strong>Category Statistics:</strong><br>
            • Sub-Categories: {subcategories}<br>
            • Total Items: {total_items}<br>
            • Active Items: {active_items}<br>
            • Stock Items: {stock_items}<br>
            • Service Items: {total_items - stock_items}<br>
        </div>
        """
        return mark_safe(html)
    
    statistics_display.short_description = 'Statistics'
    
    # Custom Actions
    @admin.action(description='✅ Activate selected categories')
    def activate_categories(self, request, queryset):
        """Activate selected categories"""
        updated = queryset.update(is_active=True)
        self.message_user(request, f'{updated} categories activated.')
    
    @admin.action(description='❌ Deactivate selected categories')
    def deactivate_categories(self, request, queryset):
        """Deactivate selected categories"""
        updated = queryset.update(is_active=False)
        self.message_user(request, f'{updated} categories deactivated.')
    
    @admin.action(description='Set valuation to Weighted Average')
    def set_valuation_weighted_avg(self, request, queryset):
        """Set valuation method to weighted average"""
        updated = queryset.update(valuation_method='WEIGHTED_AVG')
        self.message_user(request, f'{updated} categories updated to Weighted Average.')
    
    @admin.action(description='Set valuation to FIFO')
    def set_valuation_fifo(self, request, queryset):
        """Set valuation method to FIFO"""
        updated = queryset.update(valuation_method='FIFO')
        self.message_user(request, f'{updated} categories updated to FIFO.')


# ============================================================================
# ITEM SUB-CATEGORY ADMIN
# ============================================================================

@admin.register(ItemSubCategory)
class ItemSubCategoryAdmin(admin.ModelAdmin):
    """Admin configuration for Item Sub-Category"""
    
    # List Display
    list_display = [
        'name',
        'category_link',
        'company_name',
        'items_count',
        'stock_items_count',
        'id_display',
    ]
    
    # List Filters
    list_filter = [
        'category__company',
        'category',
    ]
    
    # Search
    search_fields = [
        'name',
        'category__name',
        'category__code',
        'category__company__company_name',
    ]
    
    # Ordering
    ordering = ['category__name', 'name']
    
    # Read-only fields
    readonly_fields = [
        'id',
        'detailed_stats',
    ]
    
    # Fieldsets
    fieldsets = (
        ('Basic Information', {
            'fields': ('id', 'category', 'name')
        }),
        ('Statistics', {
            'fields': ('detailed_stats',),
            'classes': ('collapse',),
        }),
    )
    
    # Autocomplete
    autocomplete_fields = ['category']

    list_select_related = ['category', 'category__company']

    # Pagination
    list_per_page = 100
    
    # Custom Methods
    @admin.display(description='Category', ordering='category__name')
    def category_link(self, obj):
        """Display category with link"""
        url = reverse('admin:inventory_management_itemcategory_change', args=[obj.category.id])
        return format_html(
            '<a href="{}">{}</a> <span style="color: gray;">({})</span>',
            url,
            obj.category.name,
            obj.category.code
        )
    
    @admin.display(description='Company')
    def company_name(self, obj):
        """Display company name"""
        return obj.category.company.company_name
    
    @admin.display(description='Items')
    def items_count(self, obj):
        """Count of items in this subcategory"""
        count = obj.items.count()
        if count > 0:
            return format_html(
                '<span style="background: #2196F3; color: white; padding: 2px 8px; '
                'border-radius: 10px; font-size: 11px;">{}</span>',
                count
            )
        return '-'
    
    @admin.display(description='Stock Items')
    def stock_items_count(self, obj):
        """Count of stock items"""
        count = obj.items.filter(is_stock_item=True).count()
        if count > 0:
            return format_html('<span style="color: green;">{}</span>', count)
        return '-'
    
    @admin.display(description='UUID')
    def id_display(self, obj):
        """Display shortened UUID"""
        return format_html(
            '<code style="font-size: 10px;">{}</code>',
            str(obj.id)
        )
    
    def detailed_stats(self, obj):
        """Detailed statistics display"""
        total_items = obj.items.count()
        active_items = obj.items.filter(is_active=True).count()
        stock_items = obj.items.filter(is_stock_item=True).count()
        service_items = obj.items.filter(is_service=True).count()
        producible = obj.items.filter(is_producible=True).count()
        tools = obj.items.filter(is_tool=True).count()
        
        html = f"""
        <div style="padding: 15px; background: #f5f5f5; border-radius: 5px;">
            <h4 style="margin-top: 0;">Sub-Category Statistics</h4>
            <table style="width: 100%; border-collapse: collapse;">
                <tr>
                    <td style="padding: 5px;"><strong>Total Items:</strong></td>
                    <td style="padding: 5px; color: #2196F3; font-weight: bold;">{total_items}</td>
                </tr>
                <tr style="background: #fff;">
                    <td style="padding: 5px;"><strong>Active Items:</strong></td>
                    <td style="padding: 5px; color: green;">{active_items}</td>
                </tr>
                <tr>
                    <td style="padding: 5px;"><strong>Stock Items:</strong></td>
                    <td style="padding: 5px;">{stock_items}</td>
                </tr>
                <tr style="background: #fff;">
                    <td style="padding: 5px;"><strong>Service Items:</strong></td>
                    <td style="padding: 5px;">{service_items}</td>
                </tr>
                <tr>
                    <td style="padding: 5px;"><strong>Producible Items:</strong></td>
                    <td style="padding: 5px;">{producible}</td>
                </tr>
                <tr style="background: #fff;">
                    <td style="padding: 5px;"><strong>Tools:</strong></td>
                    <td style="padding: 5px;">{tools}</td>
                </tr>
            </table>
        </div>
        """
        return mark_safe(html)
    
    detailed_stats.short_description = 'Detailed Statistics'


# ============================================================================
# ITEM ADMIN
# ============================================================================

@admin.register(Item)
class ItemAdmin(admin.ModelAdmin):
    """Admin configuration for Items/Products"""
    
    # List Display
    list_display = [
        'id',
        'sku',
        'name',
        'company_name',
        'category_display',
        'subcategory_display',
        'base_uom_display',
        'item_type_badges',
        'stock_info',
        'is_active',
    ]
    
    # List Filters
    list_filter = [
        'company',
        'sub_category__category',
        'sub_category',
        'is_stock_item',
        'is_service',
        'is_producible',
        'is_tool',
        'is_active',
        'is_batch_tracked',
        'is_serial_tracked',
    ]
    
    # Search
    search_fields = [
        'id',
        'sku',
        'name',
        'company__company_name',
        'sub_category__name',
        'sub_category__category__name',
    ]
    
    # List Editable
    list_editable = [
        'is_active',
    ]
    
    # Ordering
    ordering = ['sku', 'name']
    
    # Read-only fields
    readonly_fields = [
        'id',
        'item_summary',
        'uom_details',
        'tracking_info',
    ]
    
    # Fieldsets
    fieldsets = (
        ('Basic Information', {
            'fields': (
                'id',
                'sku',
                'company',
                'name',
                'sub_category',
            )
        }),
        ('Summary', {
            'fields': ('item_summary',),
            'classes': ('collapse',),
        }),
        ('Units of Measure', {
            'fields': (
                'base_uom',
                'purchase_uom',
                'sale_uom',
                'uom_details',
            )
        }),
        ('Item Type', {
            'fields': (
                'is_stock_item',
                'is_service',
                'is_producible',
                'is_tool',
            ),
            'description': 'Define the type and characteristics of this item'
        }),
        ('Inventory Settings', {
            'fields': (
                'min_stock_level',
                'reorder_qty',
            ),
            'classes': ('collapse',),
        }),
        ('Tracking', {
            'fields': (
                'is_batch_tracked',
                'is_serial_tracked',
                'tracking_info',
            ),
            'classes': ('collapse',),
        }),
        ('Status', {
            'fields': ('is_active',)
        }),
    )
    
    # Autocomplete
    autocomplete_fields = [
        'company',
        'sub_category',
        'base_uom',
        'purchase_uom',
        'sale_uom',
    ]

    list_select_related = [
        'company',
        'sub_category',
        'sub_category__category',
        'base_uom',
    ]

    # Pagination
    list_per_page = 100
    list_max_show_all = 500
    
    # Actions
    actions = [
        'activate_items',
        'deactivate_items',
        'mark_as_stock_items',
        'mark_as_service_items',
        'enable_batch_tracking',
        'enable_serial_tracking',
    ]
    
    # Custom Methods
    @admin.display(description='Company')
    def company_name(self, obj):
        """Display company name"""
        return obj.company.company_name
    
    @admin.display(description='Category')
    def category_display(self, obj):
        """Display category with link"""
        url = reverse('admin:inventory_management_itemcategory_change', 
                     args=[obj.sub_category.category.id])
        return format_html(
            '<a href="{}" title="{}">{}</a>',
            url,
            obj.sub_category.category.code,
            obj.sub_category.category.name
        )
    
    @admin.display(description='Sub-Category')
    def subcategory_display(self, obj):
        """Display subcategory with link"""
        url = reverse('admin:inventory_management_itemsubcategory_change', 
                     args=[obj.sub_category.id])
        return format_html('<a href="{}">{}</a>', url, obj.sub_category.name)
    
    @admin.display(description='Base UOM')
    def base_uom_display(self, obj):
        """Display base unit of measure"""
        return format_html(
            '<span title="{}">{}</span>',
            obj.base_uom.name,
            obj.base_uom.symbol
        )
    
    @admin.display(description='Type')
    def item_type_badges(self, obj):
        """Display item type as badges"""
        badges = []
        
        if obj.is_stock_item:
            badges.append(
                '<span style="background: #4CAF50; color: white; padding: 2px 6px; '
                'border-radius: 3px; font-size: 10px; margin-right: 3px;">STOCK</span>'
            )
        
        if obj.is_service:
            badges.append(
                '<span style="background: #2196F3; color: white; padding: 2px 6px; '
                'border-radius: 3px; font-size: 10px; margin-right: 3px;">SERVICE</span>'
            )
        
        if obj.is_producible:
            badges.append(
                '<span style="background: #FF9800; color: white; padding: 2px 6px; '
                'border-radius: 3px; font-size: 10px; margin-right: 3px;">PRODUCIBLE</span>'
            )
        
        if obj.is_tool:
            badges.append(
                '<span style="background: #9C27B0; color: white; padding: 2px 6px; '
                'border-radius: 3px; font-size: 10px; margin-right: 3px;">TOOL</span>'
            )
        
        if not badges:
            return format_html('<em style="color: gray;">Not set</em>')
        
        return format_html(''.join(badges))
    
    @admin.display(description='Stock Info')
    def stock_info(self, obj):
        """Display stock level information"""
        if not obj.is_stock_item:
            return format_html('<em style="color: gray;">N/A</em>')
        
        html = f'Min: {obj.min_stock_level}'
        if obj.reorder_qty > 0:
            html += f' | Reorder: {obj.reorder_qty}'
        
        # Add tracking badges
        tracking = []
        if obj.is_batch_tracked:
            tracking.append('Batch')
        if obj.is_serial_tracked:
            tracking.append('Serial')
        
        if tracking:
            html += f'<br><small style="color: #666;">Track: {", ".join(tracking)}</small>'
        
        return format_html(html)
    
    @admin.display(description='Status', boolean=True)
    def active_status(self, obj):
        """Display active status"""
        return obj.is_active
    
    def item_summary(self, obj):
        """Comprehensive item summary"""
        html = f"""
        <div style="padding: 15px; background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); 
                    color: white; border-radius: 10px; margin: 10px 0;">
            <h3 style="margin-top: 0; border-bottom: 2px solid rgba(255,255,255,0.3); 
                       padding-bottom: 10px;">{obj.name}</h3>
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px;">
                <div>
                    <strong>SKU:</strong> {obj.sku}<br>
                    <strong>Company:</strong> {obj.company.company_name}<br>
                    <strong>Category:</strong> {obj.sub_category.category.name}<br>
                    <strong>Sub-Category:</strong> {obj.sub_category.name}
                </div>
                <div>
                    <strong>Base UOM:</strong> {obj.base_uom.symbol} ({obj.base_uom.name})<br>
                    <strong>Purchase UOM:</strong> {obj.purchase_uom.symbol}<br>
                    <strong>Sale UOM:</strong> {obj.sale_uom.symbol}<br>
                    <strong>Status:</strong> {'✅ Active' if obj.is_active else '❌ Inactive'}
                </div>
            </div>
        </div>
        """
        return mark_safe(html)
    
    item_summary.short_description = 'Item Summary'
    
    def uom_details(self, obj):
        """Detailed UOM information"""
        same_uom = (obj.base_uom == obj.purchase_uom == obj.sale_uom)
        
        html = """
        <div style="padding: 10px; background: #fff3cd; border-radius: 5px; 
                    border-left: 4px solid #ffc107;">
            <strong>Unit of Measure Details:</strong><br>
        """
        
        if same_uom:
            html += f"""
            <div style="margin-top: 10px; padding: 10px; background: #d4edda; 
                       border-radius: 5px;">
                <strong>✓ Uniform UOM:</strong> All transactions use 
                <strong>{obj.base_uom.symbol}</strong> ({obj.base_uom.name})
            </div>
            """
        else:
            html += f"""
            <table style="width: 100%; margin-top: 10px; border-collapse: collapse;">
                <tr style="background: #f8f9fa;">
                    <th style="padding: 8px; text-align: left; border: 1px solid #dee2e6;">Type</th>
                    <th style="padding: 8px; text-align: left; border: 1px solid #dee2e6;">Symbol</th>
                    <th style="padding: 8px; text-align: left; border: 1px solid #dee2e6;">Name</th>
                </tr>
                <tr>
                    <td style="padding: 8px; border: 1px solid #dee2e6;">Base</td>
                    <td style="padding: 8px; border: 1px solid #dee2e6; font-weight: bold;">
                        {obj.base_uom.symbol}</td>
                    <td style="padding: 8px; border: 1px solid #dee2e6;">{obj.base_uom.name}</td>
                </tr>
                <tr style="background: #f8f9fa;">
                    <td style="padding: 8px; border: 1px solid #dee2e6;">Purchase</td>
                    <td style="padding: 8px; border: 1px solid #dee2e6; font-weight: bold;">
                        {obj.purchase_uom.symbol}</td>
                    <td style="padding: 8px; border: 1px solid #dee2e6;">{obj.purchase_uom.name}</td>
                </tr>
                <tr>
                    <td style="padding: 8px; border: 1px solid #dee2e6;">Sale</td>
                    <td style="padding: 8px; border: 1px solid #dee2e6; font-weight: bold;">
                        {obj.sale_uom.symbol}</td>
                    <td style="padding: 8px; border: 1px solid #dee2e6;">{obj.sale_uom.name}</td>
                </tr>
            </table>
            """
        
        html += '</div>'
        return mark_safe(html)
    
    uom_details.short_description = 'UOM Configuration'
    
    def tracking_info(self, obj):
        """Display tracking information"""
        if not obj.is_batch_tracked and not obj.is_serial_tracked:
            return mark_safe(
                '<div style="padding: 10px; background: #f8f9fa; border-radius: 5px;">'
                '<em style="color: gray;">No tracking enabled for this item</em></div>'
            )
        
        html = """
        <div style="padding: 10px; background: #e3f2fd; border-radius: 5px; 
                    border-left: 4px solid #2196F3;">
            <strong>Tracking Configuration:</strong><br><br>
        """
        
        if obj.is_batch_tracked:
            html += """
            <div style="margin-bottom: 10px;">
                ✓ <strong>Batch Tracking Enabled</strong><br>
                <small style="color: #666;">Items are tracked by batch/lot numbers</small>
            </div>
            """
        
        if obj.is_serial_tracked:
            html += """
            <div>
                ✓ <strong>Serial Tracking Enabled</strong><br>
                <small style="color: #666;">Each item has a unique serial number</small>
            </div>
            """
        
        html += '</div>'
        return mark_safe(html)
    
    tracking_info.short_description = 'Tracking Information'
    
    # Custom Actions
    @admin.action(description='✅ Activate selected items')
    def activate_items(self, request, queryset):
        """Activate selected items"""
        updated = queryset.update(is_active=True)
        self.message_user(request, f'{updated} items activated.')
    
    @admin.action(description='❌ Deactivate selected items')
    def deactivate_items(self, request, queryset):
        """Deactivate selected items"""
        updated = queryset.update(is_active=False)
        self.message_user(request, f'{updated} items deactivated.')
    
    @admin.action(description='Mark as Stock Items')
    def mark_as_stock_items(self, request, queryset):
        """Mark items as stock items"""
        updated = queryset.update(is_stock_item=True, is_service=False)
        self.message_user(request, f'{updated} items marked as stock items.')
    
    @admin.action(description='Mark as Service Items')
    def mark_as_service_items(self, request, queryset):
        """Mark items as service items"""
        updated = queryset.update(is_service=True, is_stock_item=False)
        self.message_user(request, f'{updated} items marked as service items.')
    
    @admin.action(description='Enable Batch Tracking')
    def enable_batch_tracking(self, request, queryset):
        """Enable batch tracking for selected items"""
        updated = queryset.update(is_batch_tracked=True)
        self.message_user(request, f'Batch tracking enabled for {updated} items.')
    
    @admin.action(description='Enable Serial Tracking')
    def enable_serial_tracking(self, request, queryset):
        """Enable serial tracking for selected items"""
        updated = queryset.update(is_serial_tracked=True)
        self.message_user(request, f'Serial tracking enabled for {updated} items.')


# ============================================================================
# ITEM SUPPLIER ADMIN
# ============================================================================

@admin.register(ItemSupplier)
class ItemSupplierAdmin(admin.ModelAdmin):
    list_display = [
        'item_sku',
        'item_name',
        'supplier_name',
        'supplier_sku',
        'last_purchase_price',
        'lead_time_days',
        'is_preferred',
        'updated_at',
    ]
    list_filter = [
        'is_preferred',
        'supplier',
        'item__sub_category__category',
    ]
    search_fields = [
        'item__sku',
        'item__name',
        'supplier__supplier_name',
        'supplier_sku',
    ]
    ordering = ['item__sku', 'supplier__supplier_name']
    list_editable = ['is_preferred']
    readonly_fields = ['id', 'created_at', 'updated_at']
    autocomplete_fields = ['item', 'supplier']
    list_per_page = 100
    list_select_related = ['item', 'item__company', 'supplier']

    fieldsets = (
        ('Link', {
            'fields': ('id', 'item', 'supplier'),
        }),
        ('Supplier Details', {
            'fields': ('supplier_sku', 'last_purchase_price', 'lead_time_days', 'is_preferred'),
        }),
        ('Audit', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',),
        }),
    )

    @admin.display(description='SKU', ordering='item__sku')
    def item_sku(self, obj):
        url = reverse('admin:inventory_management_item_change', args=[obj.item_id])
        return format_html('<a href="{}">{}</a>', url, obj.item.sku)

    @admin.display(description='Item', ordering='item__name')
    def item_name(self, obj):
        return obj.item.name

    @admin.display(description='Supplier', ordering='supplier__supplier_name')
    def supplier_name(self, obj):
        return obj.supplier.supplier_name


# ============================================================================
# BATCH ADMIN
# ============================================================================

@admin.register(Batch)
class BatchAdmin(admin.ModelAdmin):
    list_display = [
        'batch_number',
        'item_sku',
        'item_name',
        'company_name',
        'manufacture_date',
        'expiry_date',
        'is_active',
        'created_at',
    ]
    list_filter = [
        'company',
        'is_active',
        'manufacture_date',
        'expiry_date',
        'item__sub_category__category',
    ]
    search_fields = [
        'batch_number',
        'item__sku',
        'item__name',
        'company__company_name',
    ]
    ordering = ['item__sku', 'batch_number']
    list_editable = ['is_active']
    readonly_fields = ['id', 'created_at', 'updated_at']
    autocomplete_fields = ['company', 'item']
    list_per_page = 100
    list_select_related = ['company', 'item', 'item__sub_category']

    fieldsets = (
        ('Identification', {
            'fields': ('id', 'company', 'item', 'batch_number'),
        }),
        ('Dates', {
            'fields': ('manufacture_date', 'expiry_date'),
        }),
        ('Status', {
            'fields': ('is_active',),
        }),
        ('Audit', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',),
        }),
    )

    @admin.display(description='SKU', ordering='item__sku')
    def item_sku(self, obj):
        url = reverse('admin:inventory_management_item_change', args=[obj.item_id])
        return format_html('<a href="{}">{}</a>', url, obj.item.sku)

    @admin.display(description='Item', ordering='item__name')
    def item_name(self, obj):
        return obj.item.name

    @admin.display(description='Company', ordering='company__company_name')
    def company_name(self, obj):
        return obj.company.company_name


# ============================================================================
# SERIAL NUMBER ADMIN
# ============================================================================

@admin.register(SerialNumber)
class SerialNumberAdmin(admin.ModelAdmin):
    list_display = [
        'serial_no',
        'item_sku',
        'item_name',
        'company_name',
        'status',
        'is_active',
        'created_at',
    ]
    list_filter = [
        'company',
        'status',
        'is_active',
        'item__sub_category__category',
    ]
    search_fields = [
        'serial_no',
        'item__sku',
        'item__name',
        'company__company_name',
    ]
    ordering = ['item__sku', 'serial_no']
    list_editable = ['status', 'is_active']
    readonly_fields = ['id', 'created_at', 'updated_at']
    autocomplete_fields = ['company', 'item']
    list_per_page = 100
    list_select_related = ['company', 'item', 'item__sub_category']

    fieldsets = (
        ('Identification', {
            'fields': ('id', 'company', 'item', 'serial_no'),
        }),
        ('Status', {
            'fields': ('status', 'is_active'),
        }),
        ('Audit', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',),
        }),
    )

    @admin.display(description='SKU', ordering='item__sku')
    def item_sku(self, obj):
        url = reverse('admin:inventory_management_item_change', args=[obj.item_id])
        return format_html('<a href="{}">{}</a>', url, obj.item.sku)

    @admin.display(description='Item', ordering='item__name')
    def item_name(self, obj):
        return obj.item.name

    @admin.display(description='Company', ordering='company__company_name')
    def company_name(self, obj):
        return obj.company.company_name


# ============================================================================
# ADMIN SITE CUSTOMIZATION
# ============================================================================

# Customize admin site header and title
admin.site.site_header = "Inventory Management System"
admin.site.site_title = "Inventory Admin"
admin.site.index_title = "Welcome to Inventory Management"