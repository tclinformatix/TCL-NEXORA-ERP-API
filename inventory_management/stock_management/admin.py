from django.contrib import admin
from django.utils.html import format_html
from django.db.models import Sum

from inventory_management.stock_management.models import (
    InventoryStockLedger, WarehouseStockBalance, StockMovementType,
)

# ── colour maps ──────────────────────────────────────────────────────────────

_MOVEMENT_COLOUR = {
    'PURCHASE_RECEIPT':       '#10b981',  # green  — stock in
    'OPENING_STOCK':          '#3b82f6',  # blue
    'SALES_RETURN':           '#22c55e',  # light green
    'INTERNAL_TRANSFER_IN':   '#06b6d4',  # cyan
    'ADJUSTMENT_IN':          '#84cc16',  # lime
    'REVERSAL_RECEIPT':       '#ef4444',  # red    — stock out (reversal)
    'SALES_ISSUE':            '#f59e0b',  # amber
    'PRODUCTION_ISSUE':       '#eab308',  # yellow
    'PRODUCTION_RECEIPT':     '#14b8a6',  # teal
    'INTERNAL_TRANSFER_OUT':  '#8b5cf6',  # purple
    'ADJUSTMENT_OUT':         '#f97316',  # orange
}


# ── WarehouseStockBalance ─────────────────────────────────────────────────────

@admin.register(WarehouseStockBalance)
class WarehouseStockBalanceAdmin(admin.ModelAdmin):
    """
    Current on-hand balance per (item, warehouse).
    Read-only — updated automatically by stock posting services.
    """
    list_display = [
        'item_name', 'warehouse_name', 'company_name',
        'quantity_display', 'average_unit_cost', 'total_value_display',
        'last_updated_at',
    ]
    list_filter  = [
        'company', 'warehouse', 'item__sub_category__category',
    ]
    search_fields = [
        'item__name', 'item__sku',
        'warehouse__name', 'warehouse__code',
        'company__company_name',
    ]
    ordering      = ['item__name', 'warehouse__name']
    list_per_page = 100

    readonly_fields = [
        'company', 'item', 'warehouse',
        'quantity', 'total_value', 'average_unit_cost', 'last_updated_at',
        'ledger_entry_count',
    ]

    fieldsets = (
        ('Location', {'fields': ('company', 'item', 'warehouse')}),
        ('Balance', {'fields': ('quantity', 'total_value', 'average_unit_cost')}),
        ('History', {'fields': ('ledger_entry_count', 'last_updated_at')}),
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.display(description='Item', ordering='item__name')
    def item_name(self, obj):
        return format_html(
            '{} <small style="color:#888;">({})</small>',
            obj.item.name, obj.item.sku,
        )

    @admin.display(description='Warehouse', ordering='warehouse__name')
    def warehouse_name(self, obj):
        return obj.warehouse.name

    @admin.display(description='Company', ordering='company__company_name')
    def company_name(self, obj):
        return obj.company.company_name

    @admin.display(description='Qty on Hand', ordering='quantity')
    def quantity_display(self, obj):
        colour = '#10b981' if obj.quantity > 0 else '#ef4444'
        return format_html(
            '<strong style="color:{};">{}</strong>', colour, obj.quantity,
        )

    @admin.display(description='Total Value', ordering='total_value')
    def total_value_display(self, obj):
        return format_html('<strong>{}</strong>', obj.total_value)

    def ledger_entry_count(self, obj):
        count = InventoryStockLedger.objects.filter(
            item=obj.item, warehouse=obj.warehouse
        ).count()
        return format_html(
            '<span style="color:#3b82f6;">{} ledger entries</span>', count
        )
    ledger_entry_count.short_description = 'Ledger Entries'


# ── InventoryStockLedger ─────────────────────────────────────────────────────

@admin.register(InventoryStockLedger)
class InventoryStockLedgerAdmin(admin.ModelAdmin):
    """
    Immutable append-only ledger. No add / edit / delete permitted from admin.
    """
    list_display = [
        'movement_badge', 'item_name', 'warehouse_name',
        'date', 'qty_in_display', 'qty_out_display',
        'unit_cost', 'running_quantity',
        'grn_link', 'is_reversal', 'created_at',
    ]
    list_filter  = [
        'movement_type', 'is_reversal',
        'date', 'warehouse', 'company',
        'item__sub_category__category',
    ]
    search_fields = [
        'item__name', 'item__sku',
        'warehouse__name',
        'grn__grn_no',
        'company__company_name',
    ]
    date_hierarchy  = 'date'
    ordering        = ['-date', '-created_at']
    list_per_page   = 100

    readonly_fields = [
        'id', 'company', 'movement_type', 'item', 'warehouse', 'date',
        'quantity_in', 'quantity_out', 'unit_cost', 'total_cost',
        'running_quantity', 'running_value',
        'grn', 'grn_line', 'journal_entry',
        'is_reversal', 'reversal_of',
        'created_at', 'created_by',
    ]

    fieldsets = (
        ('Movement', {
            'fields': ('id', 'company', 'movement_type', 'date', 'is_reversal', 'reversal_of'),
        }),
        ('Item & Location', {
            'fields': ('item', 'warehouse'),
        }),
        ('Quantities', {
            'fields': ('quantity_in', 'quantity_out', 'unit_cost', 'total_cost'),
        }),
        ('Running Balance', {
            'fields': ('running_quantity', 'running_value'),
        }),
        ('Source Documents', {
            'fields': ('grn', 'grn_line', 'journal_entry'),
        }),
        ('Audit', {
            'fields': ('created_at', 'created_by'),
            'classes': ('collapse',),
        }),
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description='Movement Type', ordering='movement_type')
    def movement_badge(self, obj):
        colour = _MOVEMENT_COLOUR.get(obj.movement_type, '#6b7280')
        label = obj.get_movement_type_display()
        return format_html(
            '<span style="color:{};font-weight:600;">{}</span>', colour, label,
        )

    @admin.display(description='Item', ordering='item__name')
    def item_name(self, obj):
        return format_html(
            '{} <small style="color:#888;">({})</small>',
            obj.item.name, obj.item.sku,
        )

    @admin.display(description='Warehouse', ordering='warehouse__name')
    def warehouse_name(self, obj):
        return obj.warehouse.name

    @admin.display(description='In', ordering='quantity_in')
    def qty_in_display(self, obj):
        if obj.quantity_in:
            return format_html('<span style="color:#10b981;font-weight:600;">+{}</span>', obj.quantity_in)
        return '—'

    @admin.display(description='Out', ordering='quantity_out')
    def qty_out_display(self, obj):
        if obj.quantity_out:
            return format_html('<span style="color:#ef4444;font-weight:600;">−{}</span>', obj.quantity_out)
        return '—'

    @admin.display(description='GRN', ordering='grn__grn_no')
    def grn_link(self, obj):
        if not obj.grn_id:
            return '—'
        from django.urls import reverse
        url = reverse('admin:manage_material_recieve_goodsreceiptnote_change', args=[obj.grn_id])
        return format_html('<a href="{}">{}</a>', url, obj.grn.grn_no)
