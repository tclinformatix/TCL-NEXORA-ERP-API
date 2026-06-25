from django.contrib import admin
from django.utils.html import format_html

from .models import (
    StockAdjustment,
    StockAdjustmentLineItem,
    PhysicalCount,
    PhysicalCountLineItem,
)


class StockAdjustmentLineItemInline(admin.TabularInline):
    model = StockAdjustmentLineItem
    extra = 0
    min_num = 0

    fields = (
        'line_no', 'item', 'direction', 'quantity',
        'entered_quantity', 'entered_uom', 'bin', 'batch',
        'unit_cost', 'total_cost', 'remarks',
        'created_by', 'last_updated_by',
    )
    readonly_fields = ('total_cost',)

    # raw_id_fields prevents Django from rendering a full <select> with every row
    # in the related table — critical for large item/batch/bin catalogs
    raw_id_fields = (
        'item', 'entered_uom', 'bin', 'batch',
        'created_by', 'last_updated_by',
    )

    def get_queryset(self, request):
        return (
            super().get_queryset(request)
            .select_related('item', 'entered_uom', 'bin', 'batch')
        )


@admin.register(StockAdjustment)
class StockAdjustmentAdmin(admin.ModelAdmin):
    list_display = (
        'adjustment_no', 'company_name', 'warehouse_name',
        'status_badge', 'adjustment_date', 'adjustment_value_base',
        'is_reversed', 'created_at',
    )
    list_filter = ('status', 'is_reversed', 'adjustment_date', 'warehouse')
    search_fields = ('adjustment_no', 'reason', 'remarks')
    date_hierarchy = 'adjustment_date'
    ordering = ('-created_at',)

    # Avoids a full <select> rendered from every related table on load
    raw_id_fields = (
        'company', 'warehouse', 'cost_center', 'physical_count',
        'approved_by', 'rejected_by', 'journal_entry',
        'reversal_of', 'created_by', 'last_updated_by',
    )

    readonly_fields = (
        'adjustment_no', 'adjustment_value_base',
        'approved_at', 'rejected_at',
        'created_at', 'last_updated_at',
    )

    fieldsets = (
        ('Reference', {
            'fields': ('adjustment_no', 'company', 'warehouse', 'cost_center', 'physical_count'),
        }),
        ('Details', {
            'fields': ('status', 'adjustment_date', 'reason', 'remarks'),
        }),
        ('Financials', {
            'fields': ('adjustment_value_base', 'journal_entry'),
        }),
        ('Approval / Rejection', {
            'classes': ('collapse',),
            'fields': (
                'approved_by', 'approved_at',
                'rejected_by', 'rejected_at', 'rejection_reason',
            ),
        }),
        ('Reversal', {
            'classes': ('collapse',),
            'fields': ('is_reversed', 'reversal_of'),
        }),
        ('Audit', {
            'classes': ('collapse',),
            'fields': ('created_at', 'created_by', 'last_updated_at', 'last_updated_by'),
        }),
    )

    inlines = [StockAdjustmentLineItemInline]

    # list_select_related resolves list_display FKs in a single JOIN rather than N+1
    list_select_related = ('company', 'warehouse')

    def get_queryset(self, request):
        return (
            super().get_queryset(request)
            .select_related('company', 'warehouse')
        )

    def company_name(self, obj):
        return obj.company.company_name if obj.company else '-'
    company_name.short_description = 'Company'
    company_name.admin_order_field = 'company__company_name'

    def warehouse_name(self, obj):
        return obj.warehouse.name if obj.warehouse else '-'
    warehouse_name.short_description = 'Warehouse'
    warehouse_name.admin_order_field = 'warehouse__name'

    def status_badge(self, obj):
        colours = {
            'DRAFT': '#6c757d',
            'PENDING_APPROVAL': '#fd7e14',
            'APPROVED': '#198754',
            'REJECTED': '#dc3545',
            'REVERSED': '#0dcaf0',
        }
        colour = colours.get(obj.status, '#6c757d')
        return format_html(
            '<span style="background:{};color:#fff;padding:2px 8px;border-radius:4px;font-size:11px">{}</span>',
            colour, obj.get_status_display(),
        )
    status_badge.short_description = 'Status'
    status_badge.admin_order_field = 'status'


# ---------------------------------------------------------------------------
# Physical Count
# ---------------------------------------------------------------------------

class PhysicalCountLineItemInline(admin.TabularInline):
    model = PhysicalCountLineItem
    extra = 0
    min_num = 0

    fields = ('line_no', 'item', 'system_quantity', 'counted_quantity', 'variance', 'remarks')
    readonly_fields = ('variance',)
    raw_id_fields = ('item',)

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('item')


@admin.register(PhysicalCount)
class PhysicalCountAdmin(admin.ModelAdmin):
    list_display = (
        'count_no', 'company_name', 'warehouse_name',
        'status', 'count_date', 'counted_by_name', 'created_at',
    )
    list_filter = ('status', 'count_date', 'warehouse')
    search_fields = ('count_no', 'remarks')
    date_hierarchy = 'count_date'
    ordering = ('-created_at',)

    raw_id_fields = (
        'company', 'warehouse', 'counted_by',
        'created_by', 'last_updated_by',
    )

    readonly_fields = ('count_no', 'created_at', 'last_updated_at')

    fieldsets = (
        ('Reference', {
            'fields': ('count_no', 'company', 'warehouse'),
        }),
        ('Details', {
            'fields': ('status', 'count_date', 'counted_by', 'remarks'),
        }),
        ('Audit', {
            'classes': ('collapse',),
            'fields': ('created_at', 'created_by', 'last_updated_at', 'last_updated_by'),
        }),
    )

    inlines = [PhysicalCountLineItemInline]

    list_select_related = ('company', 'warehouse', 'counted_by')

    def get_queryset(self, request):
        return (
            super().get_queryset(request)
            .select_related('company', 'warehouse', 'counted_by')
        )

    def company_name(self, obj):
        return obj.company.company_name if obj.company else '-'
    company_name.short_description = 'Company'
    company_name.admin_order_field = 'company__company_name'

    def warehouse_name(self, obj):
        return obj.warehouse.name if obj.warehouse else '-'
    warehouse_name.short_description = 'Warehouse'
    warehouse_name.admin_order_field = 'warehouse__name'

    def counted_by_name(self, obj):
        return obj.counted_by.employee_full_name if obj.counted_by else '-'
    counted_by_name.short_description = 'Counted By'
    counted_by_name.admin_order_field = 'counted_by__employee_full_name'
