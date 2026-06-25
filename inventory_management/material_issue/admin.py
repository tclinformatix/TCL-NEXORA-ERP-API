from django.contrib import admin
from django.utils.html import format_html
from django.urls import reverse

from inventory_management.material_issue.models import (
    MaterialIssue, MaterialIssueLineItem, MaterialIssueStatus,
)

# ── colour map ───────────────────────────────────────────────────────────────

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


# ── Inline ───────────────────────────────────────────────────────────────────

class MaterialIssueLineItemInline(admin.TabularInline):
    model      = MaterialIssueLineItem
    extra      = 0
    can_delete = False
    fields = [
        'line_no', 'item', 'quantity', 'entered_quantity', 'entered_uom',
        'bin', 'batch', 'unit_cost', 'total_cost', 'remarks','created_by'
    ]
    readonly_fields = ['line_no', 'unit_cost', 'total_cost']
    # raw_id_fields prevents loading thousands of options in dropdowns
    raw_id_fields = ['item', 'entered_uom', 'bin', 'batch', 'requisition_line','created_by']

    # def has_add_permission(self, request, obj=None):
    #     return False


# ── MaterialIssue ─────────────────────────────────────────────────────────────

@admin.register(MaterialIssue)
class MaterialIssueAdmin(admin.ModelAdmin):
    list_display = [
        'issue_no', 'company_display', 'warehouse_display',
        'project_display', 'issue_date', 'issued_by_display',
        'status_badge', 'issue_value_base', 'is_reversed_display',
        'created_at',
    ]
    list_filter  = [
        'status', 'is_reversed', 'issue_date',
        'warehouse', 'company',
    ]
    search_fields = [
        'issue_no',
        'warehouse__name',
        'project__name',
        'cost_center__name',
        'requisition__requisition_no',
    ]
    date_hierarchy  = 'issue_date'
    list_per_page   = 50
    ordering        = ['-created_at']

    # Resolve all list-display FK columns in a single JOIN — no N+1 per row
    list_select_related = [
        'company', 'warehouse', 'project', 'issued_by',
    ]

    readonly_fields = ['id', 'issue_no', 'created_at', 'last_updated_at']

    # raw_id_fields avoids loading full queryset into <select> for large tables
    raw_id_fields = [
        'company', 'warehouse', 'project', 'cost_center', 'requisition',
        'issued_by', 'approved_by', 'rejected_by',
        'journal_entry', 'reversal_of',
        'created_by', 'last_updated_by',
    ]

    fieldsets = (
        ('Identification', {
            'fields': ('id', 'issue_no', 'company', 'requisition'),
        }),
        ('Issue Details', {
            'fields': (
                'issue_date', 'warehouse', 'issued_by',
                'project', 'cost_center', 'purpose',
                'status', 'remarks',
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
        ('Accounting', {
            'fields': ('journal_entry', 'issue_value_base'),
        }),
        ('Reversal', {
            'fields': ('is_reversed', 'reversal_of'),
        }),
        ('Audit', {
            'fields': ('created_at', 'created_by', 'last_updated_at', 'last_updated_by'),
            'classes': ('collapse',),
        }),
    )
    inlines = [MaterialIssueLineItemInline]

    @admin.display(description='Company', ordering='company__company_name')
    def company_display(self, obj):
        return obj.company.company_short_name or obj.company.company_name if obj.company_id else '—'

    @admin.display(description='Warehouse', ordering='warehouse__name')
    def warehouse_display(self, obj):
        return obj.warehouse.name if obj.warehouse_id else '—'

    @admin.display(description='Project', ordering='project__name')
    def project_display(self, obj):
        return obj.project.project_name if obj.project_id else '—'

    @admin.display(description='Issued By')
    def issued_by_display(self, obj):
        return str(obj.issued_by) if obj.issued_by_id else '—'

    @admin.display(description='Status', ordering='status')
    def status_badge(self, obj):
        return _status_badge(obj.status, obj.get_status_display())

    @admin.display(description='Reversed?', boolean=True)
    def is_reversed_display(self, obj):
        return obj.is_reversed


# ── MaterialIssueLineItem standalone ─────────────────────────────────────────

@admin.register(MaterialIssueLineItem)
class MaterialIssueLineItemAdmin(admin.ModelAdmin):
    list_display = [
        'line_no', 'issue_link', 'item_display',
        'quantity', 'unit_cost', 'total_cost',
    ]
    list_filter   = ['material_issue__status', 'material_issue__warehouse']
    search_fields = [
        'material_issue__issue_no',
        'item__name',
    ]
    ordering      = ['-material_issue__created_at', 'line_no']
    list_per_page = 100

    list_select_related = ['material_issue', 'item']

    readonly_fields = [
        'material_issue', 'line_no', 'item',
        'quantity', 'entered_quantity', 'entered_uom',
        'bin', 'batch', 'unit_cost', 'total_cost',
        'created_at', 'created_by', 'last_updated_at', 'last_updated_by',
    ]

    # def has_add_permission(self, request):
    #     return False

    # def has_change_permission(self, request, obj=None):
    #     return False

    @admin.display(description='Material Issue', ordering='material_issue__issue_no')
    def issue_link(self, obj):
        url = reverse('admin:material_issue_materialissue_change', args=[obj.material_issue_id])
        return format_html('<a href="{}">{}</a>', url, obj.material_issue.issue_no)

    @admin.display(description='Item', ordering='item__name')
    def item_display(self, obj):
        return obj.item.name if obj.item_id else '—'
