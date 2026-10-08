from django.contrib import admin
from django.utils.html import format_html
from django.urls import reverse

from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteLineItem, GoodsReceiptNoteStatus,
)

# ── colour maps ──────────────────────────────────────────────────────────────

_GRN_STATUS_COLOUR = {
    'DRAFT':              ('#6b7280', '#f3f4f6'),
    'PENDING_INSPECTION': ('#f59e0b', '#fff8e1'),
    'INSPECTED':          ('#3b82f6', '#e3f2fd'),
    'PENDING_APPROVAL':   ('#8b5cf6', '#f5f3ff'),
    'APPROVED':           ('#10b981', '#e8f5e9'),
    'REJECTED':           ('#ef4444', '#fdecea'),
    'REVERSED':           ('#64748b', '#f1f5f9'),
}


def _status_badge(status, label):
    fg, bg = _GRN_STATUS_COLOUR.get(status, ('#6b7280', '#f3f4f6'))
    return format_html(
        '<span style="background:{};color:{};padding:2px 10px;border-radius:12px;'
        'font-size:11px;font-weight:600;">{}</span>',
        bg, fg, label,
    )


# ── GoodsReceiptNoteLineItem inline ─────────────────────────────────────────

class GRNLineItemInline(admin.TabularInline):
    model   = GoodsReceiptNoteLineItem
    extra   = 0
    can_delete = False
    fields  = [
        'line_no', 'item_name', 'po_line_item',
        'received_quantity', 'accepted_quantity', 'rejected_quantity',
        'transport_cost', 'load_unload_cost',
    ]
    readonly_fields = ['line_no', 'item_name', 'po_line_item',
                       'received_quantity', 'accepted_quantity', 'rejected_quantity']

    @admin.display(description='Item')
    def item_name(self, obj):
        try:
            return obj.po_line_item.item.name
        except Exception:
            return '—'

    def has_add_permission(self, request, obj=None):
        return False


# ── GoodsReceiptNote ─────────────────────────────────────────────────────────

@admin.register(GoodsReceiptNote)
class GoodsReceiptNoteAdmin(admin.ModelAdmin):
    list_display = [
        'grn_no', 'challan_no','po_link', 'supplier_display',
        'receive_date', 'warehouse_display',
        'status_badge', 'grn_value_base', 'is_reversed_display',
        'created_at',
    ]
    list_filter  = [
        'status', 'is_reversed', 'receive_date',
        'warehouse', 'purchase_order__supplier',
    ]
    search_fields = [
        'grn_no', 'challan_no',
        'purchase_order__po_no',
        'purchase_order__supplier__supplier_name',
        'warehouse__name',
    ]
    date_hierarchy  = 'receive_date'
    list_per_page   = 50
    ordering        = ['-created_at']

    # The transport exchange rate is derived from FX Rates, never typed.
    readonly_fields = ['id','created_at','last_updated_at','transport_cost_exchange_rate']

    # readonly_fields = [
    #     'id', 'grn_no', 'purchase_order', 'challan_no', 'receive_date', 'received_by',
    #     'warehouse', 'status',
    #     'total_transport_cost', 'total_transport_cost_base',
    #     'total_load_unload_cost', 'total_load_unload_cost_base',
    #     'inspection_remarks', 'inspected_by', 'inspected_at',
    #     'approved_by', 'approved_at',
    #     'rejected_by', 'rejected_at', 'rejection_reason',
    #     'journal_entry', 'purchase_payable', 'grn_value_base',
    #     'is_reversed', 'reversal_of',
    #     'created_at', 'created_by', 'last_updated_at', 'last_updated_by',
    # ]

    fieldsets = (
        ('Identification', {
            'fields': ('id', 'grn_no', 'purchase_order', 'challan_no'),
        }),
        ('Receipt Details', {
            'fields': ('receive_date', 'received_by', 'warehouse', 'status', 'remarks'),
        }),
        ('Landed Costs', {
            'fields': (
                'transport_cost_currency', 'transport_cost_exchange_rate',
                'total_transport_cost', 'total_transport_cost_base',
                'total_load_unload_cost', 'total_load_unload_cost_base',
            ),
            'classes': ('collapse',),
        }),
        ('Inspection', {
            'fields': ('inspection_remarks', 'inspected_by', 'inspected_at'),
            'classes': ('collapse',),
        }),
        ('Approval', {
            'fields': ('approved_by', 'approved_at'),
            'classes': ('collapse',),
        }),
        ('Rejection', {
            'fields': ('rejected_by', 'rejected_at', 'rejection_reason'),
            'classes': ('collapse',),
        }),
        ('Accounting & Payable', {
            'fields': ('journal_entry', 'purchase_payable', 'grn_value_base'),
        }),
        ('Reversal', {
            'fields': ('is_reversed', 'reversal_of'),
        }),
        ('Audit', {
            'fields': ('created_at', 'created_by', 'last_updated_at', 'last_updated_by'),
            'classes': ('collapse',),
        }),
    )
    inlines = [GRNLineItemInline]

    # def has_add_permission(self, request):
    #     return False  # GRNs created via API only

    # def has_change_permission(self, request, obj=None):
    #     return False  # lifecycle managed via API

    @admin.display(description='GRN No', ordering='grn_no')
    def grn_no(self, obj):
        return obj.grn_no

    @admin.display(description='Purchase Order', ordering='purchase_order__po_no')
    def po_link(self, obj):
        if not obj.purchase_order_id:
            return '—'
        url = reverse('admin:procurement_purchaseorder_change', args=[obj.purchase_order_id])
        return format_html('<a href="{}">{}</a>', url, obj.purchase_order.po_no)

    @admin.display(description='Supplier')
    def supplier_display(self, obj):
        try:
            return obj.purchase_order.supplier.supplier_name
        except Exception:
            return '—'

    @admin.display(description='Warehouse', ordering='warehouse__name')
    def warehouse_display(self, obj):
        return obj.warehouse.name if obj.warehouse_id else '—'

    @admin.display(description='Status', ordering='status')
    def status_badge(self, obj):
        return _status_badge(obj.status, obj.get_status_display())

    @admin.display(description='Reversed?', boolean=True)
    def is_reversed_display(self, obj):
        return obj.is_reversed


# ── GoodsReceiptNoteLineItem standalone ──────────────────────────────────────

@admin.register(GoodsReceiptNoteLineItem)
class GoodsReceiptNoteLineItemAdmin(admin.ModelAdmin):
    list_display = [
        'line_no', 'grn_link', 'item_name',
        'received_quantity', 'accepted_quantity', 'rejected_quantity',
        'transport_cost', 'load_unload_cost',
    ]
    list_filter   = ['grn__status', 'grn__warehouse']
    search_fields = [
        'grn__grn_no', 'po_line_item__item__name',
        'grn__purchase_order__po_no',
    ]
    ordering      = ['-grn__created_at', 'line_no']
    list_per_page = 100
    readonly_fields = [
        'grn', 'line_no', 'po_line_item',
        'received_quantity', 'accepted_quantity', 'rejected_quantity',
        'rejection_reason', 'transport_cost', 'load_unload_cost',
        'created_at', 'created_by', 'last_updated_at', 'last_updated_by',
    ]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.display(description='GRN', ordering='grn__grn_no')
    def grn_link(self, obj):
        url = reverse('admin:manage_material_recieve_goodsreceiptnote_change', args=[obj.grn_id])
        return format_html('<a href="{}">{}</a>', url, obj.grn.grn_no)

    @admin.display(description='Item')
    def item_name(self, obj):
        try:
            return obj.po_line_item.item.name
        except Exception:
            return '—'
