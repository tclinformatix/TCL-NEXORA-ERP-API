from django.contrib import admin
from django.utils.html import format_html
from django.urls import reverse

from .models import StockTransfer, StockTransferStatus, StockTransferLineItem

_STATUS_COLOUR = {
    'DRAFT':            ('#6b7280', '#f3f4f6'),
    'PENDING_APPROVAL': ('#8b5cf6', '#f5f3ff'),
    'APPROVED':         ('#10b981', '#e8f5e9'),
    'REJECTED':         ('#ef4444', '#fdecea'),
    'REVERSED':         ('#64748b', '#f1f5f9'),
}


def _status_badge(status, label):
    fg, bg = _STATUS_COLOUR.get(status, ('#6b7280', '#f3f4f6'))
    return format_html(
        '<span style="background:{};color:{};padding:2px 10px;border-radius:12px;'
        'font-size:11px;font-weight:600;">{}</span>',
        bg, fg, label,
    )


# ── StockTransferLineItem inline ─────────────────────────────────────────────

class StockTransferLineItemInline(admin.TabularInline):
    model = StockTransferLineItem
    extra = 0
    can_delete = False
    fields = [
        'line_no', 'item', 'quantity', 'entered_quantity', 'entered_uom',
        'source_bin', 'destination_bin', 'batch', 'unit_cost', 'total_cost',
        'created_by', 'remarks',
    ]
    readonly_fields = ['line_no', 'unit_cost', 'total_cost']
    raw_id_fields = ['item', 'entered_uom', 'source_bin', 'destination_bin', 'batch', 'created_by']

    # def has_add_permission(self, request, obj=None):
    #     return False


# ── StockTransfer ─────────────────────────────────────────────────────────────

@admin.register(StockTransfer)
class StockTransferAdmin(admin.ModelAdmin):
    list_display = [
        'transfer_no',
        'company_display',
        'source_warehouse_display',
        'destination_warehouse_display',
        'transfer_date',
        'transferred_by_display',
        'status_badge',
        'transfer_value_base',
        'is_reversed_display',
        'created_at',
    ]
    list_filter = [
        'status',
        'is_reversed',
        'transfer_date',
        'company',
        'source_warehouse',
        'destination_warehouse',
    ]
    search_fields = [
        'transfer_no',
        'company__company_name',
        'source_warehouse__name',
        'destination_warehouse__name',
    ]
    date_hierarchy = 'transfer_date'
    ordering = ['-created_at']
    list_per_page = 50

    list_select_related = [
        'company',
        'source_warehouse',
        'destination_warehouse',
        'transferred_by',
    ]

    readonly_fields = ['id', 'transfer_no', 'created_at', 'last_updated_at']

    raw_id_fields = [
        'company', 'source_warehouse', 'destination_warehouse',
        'transferred_by', 'approved_by', 'rejected_by',
        'reversal_of', 'created_by', 'last_updated_by',
    ]

    fieldsets = (
        ('Identification', {
            'fields': ('id', 'transfer_no', 'company'),
        }),
        ('Transfer Details', {
            'fields': (
                'transfer_date',
                'source_warehouse', 'destination_warehouse',
                'transferred_by', 'status', 'reason', 'remarks',
            ),
        }),
        ('Approval', {
            'fields': ('approved_by', 'approved_at'),
            'classes': ('collapse',),
        }),
        ('Rejection', {
            'fields': ('rejected_by', 'rejected_at', 'rejection_reason'),
            'classes': ('collapse',),
        }),
        ('Valuation', {
            'fields': ('transfer_value_base',),
        }),
        ('Reversal', {
            'fields': ('is_reversed', 'reversal_of'),
        }),
        ('Audit', {
            'fields': ('created_at', 'created_by', 'last_updated_at', 'last_updated_by'),
            'classes': ('collapse',),
        }),
    )

    inlines = [StockTransferLineItemInline]

    @admin.display(description='Company', ordering='company__company_name')
    def company_display(self, obj):
        return obj.company.company_short_name or obj.company.company_name if obj.company_id else '—'

    @admin.display(description='From', ordering='source_warehouse__name')
    def source_warehouse_display(self, obj):
        return obj.source_warehouse.name if obj.source_warehouse_id else '—'

    @admin.display(description='To', ordering='destination_warehouse__name')
    def destination_warehouse_display(self, obj):
        return obj.destination_warehouse.name if obj.destination_warehouse_id else '—'

    @admin.display(description='Transferred By')
    def transferred_by_display(self, obj):
        return str(obj.transferred_by) if obj.transferred_by_id else '—'

    @admin.display(description='Status', ordering='status')
    def status_badge(self, obj):
        return _status_badge(obj.status, obj.get_status_display())

    @admin.display(description='Reversed?', boolean=True)
    def is_reversed_display(self, obj):
        return obj.is_reversed


# ── StockTransferLineItem standalone ─────────────────────────────────────────

@admin.register(StockTransferLineItem)
class StockTransferLineItemAdmin(admin.ModelAdmin):
    list_display = [
        'line_no',
        'transfer_link',
        'item_display',
        'quantity',
        'unit_cost',
        'total_cost',
        'batch',
    ]
    list_filter = [
        'stock_transfer__status',
        'stock_transfer__company',
        'stock_transfer__source_warehouse',
    ]
    search_fields = [
        'stock_transfer__transfer_no',
        'item__name',
        'item__sku',
    ]
    ordering = ['-stock_transfer__created_at', 'line_no']
    list_per_page = 100

    list_select_related = ['stock_transfer', 'item', 'batch']

    readonly_fields = [
        'stock_transfer', 'line_no', 'item',
        'quantity', 'entered_quantity', 'entered_uom',
        'source_bin', 'destination_bin', 'batch',
        'unit_cost', 'total_cost',
        'created_at', 'created_by', 'last_updated_at', 'last_updated_by',
    ]

    # def has_add_permission(self, request):
    #     return False

    # def has_change_permission(self, request, obj=None):
    #     return False

    @admin.display(description='Transfer', ordering='stock_transfer__transfer_no')
    def transfer_link(self, obj):
        url = reverse('admin:stock_transfer_stocktransfer_change', args=[obj.stock_transfer_id])
        return format_html('<a href="{}">{}</a>', url, obj.stock_transfer.transfer_no)

    @admin.display(description='Item', ordering='item__name')
    def item_display(self, obj):
        return format_html(
            '{} <small style="color:#888;">({})</small>',
            obj.item.name, obj.item.sku,
        ) if obj.item_id else '—'
