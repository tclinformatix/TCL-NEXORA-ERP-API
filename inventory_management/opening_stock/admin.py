from django.contrib import admin
from django.utils.html import format_html

from .models import OpeningStock, OpeningStockLineItem


class OpeningStockLineItemInline(admin.TabularInline):
    model = OpeningStockLineItem
    extra = 0
    min_num = 0

    fields = (
        'line_no',
        'item',
        'quantity',
        'entered_quantity',
        'entered_uom',
        'bin',
        'batch',
        'serial_numbers',
        'unit_cost',
        'total_cost',
        'remarks',
        'created_by',
        'last_updated_by',
    )

    readonly_fields = ('total_cost',)

    raw_id_fields = (
        'item',
        'entered_uom',
        'bin',
        'batch',
        'created_by',
        'last_updated_by',
    )

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related(
                'item',
                'entered_uom',
                'bin',
                'batch',
            )
        )


@admin.register(OpeningStock)
class OpeningStockAdmin(admin.ModelAdmin):
    list_display = (
        'opening_no',
        'company_name',
        'warehouse_name',
        'status_badge',
        'opening_date',
        'opening_value_base',
        'is_reversed',
        'created_at',
    )

    list_filter = (
        'status',
        'is_reversed',
        'opening_date',
        'warehouse',
    )

    search_fields = (
        'opening_no',
        'remarks',
    )

    date_hierarchy = 'opening_date'

    ordering = ('-created_at',)

    raw_id_fields = (
        'company',
        'warehouse',
        'cost_center',
        'equity_account',
        'approved_by',
        'rejected_by',
        'journal_entry',
        'reversal_of',
        'created_by',
        'last_updated_by',
    )

    readonly_fields = (
        'opening_no',
        'opening_value_base',
        'approved_at',
        'rejected_at',
        'created_at',
        'last_updated_at',
    )

    fieldsets = (
        (
            'Reference',
            {
                'fields': (
                    'opening_no',
                    'company',
                    'warehouse',
                    'cost_center',
                    'equity_account',
                )
            },
        ),
        (
            'Details',
            {
                'fields': (
                    'status',
                    'opening_date',
                    'remarks',
                )
            },
        ),
        (
            'Financials',
            {
                'fields': (
                    'opening_value_base',
                    'journal_entry',
                )
            },
        ),
        (
            'Approval / Rejection',
            {
                'classes': ('collapse',),
                'fields': (
                    'approved_by',
                    'approved_at',
                    'rejected_by',
                    'rejected_at',
                    'rejection_reason',
                ),
            },
        ),
        (
            'Reversal',
            {
                'classes': ('collapse',),
                'fields': (
                    'is_reversed',
                    'reversal_of',
                ),
            },
        ),
        (
            'Audit',
            {
                'classes': ('collapse',),
                'fields': (
                    'created_at',
                    'created_by',
                    'last_updated_at',
                    'last_updated_by',
                ),
            },
        ),
    )

    inlines = [OpeningStockLineItemInline]

    list_select_related = (
        'company',
        'warehouse',
        'cost_center',
    )

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related(
                'company',
                'warehouse',
                'cost_center',
            )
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
            colour,
            obj.get_status_display(),
        )

    status_badge.short_description = 'Status'
    status_badge.admin_order_field = 'status'