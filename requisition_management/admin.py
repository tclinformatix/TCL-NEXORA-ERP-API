from django.contrib import admin
from django.db.models import Sum, Count, F
from django.utils.html import format_html
from django.urls import reverse
from django.utils import timezone
from .models import Requisition, RequisitionLineItem
from .requisition_summary.models import DailyRequisitionSummaryHeader, DailyRequisitionSummaryLineItem
from system_manager.signatory_layer.models import ERPSignatoryApproval

class RequisitionLineItemInline(admin.TabularInline):
    """Inline for viewing/editing line items within requisition"""
    model = RequisitionLineItem
    extra = 0
    min_num = 0

    fields = (
        'line_no', 'display_id', 'requisition_item', 'requisition_item_type',
        'requisition_quantity', 'unit', 'unit_price', 'line_total',
        'order_status', 'receive_status', 'project_work','boq_budgeting_line'
    )

    readonly_fields = ('display_id', 'line_no', 'line_total')

    def display_id(self, obj):
        return obj.id
    display_id.short_description = 'ID'
    
    raw_id_fields = ['requisition_item', 'unit', 'project_work','boq_budgeting_line']
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'requisition_item', 'unit', 'project_work','boq_budgeting_line'
        )


@admin.register(Requisition)
class RequisitionAdmin(admin.ModelAdmin):
    """Admin for Requisition with analytics and easy management"""
    
    list_display = (
        'requisition_no', 'project_link', 'status_badge',
        'priority_badge', 'from_store', 'to_store',
        'line_count', 'formatted_total', 'requested_by', 'created_at','remarks'
    )
    
    list_filter = (
        'requisition_status', 'priority', 'raised_for_purchase_order',
        'created_at', 'project', 'from_store', 'to_store'
    )
    
    search_fields = (
        'requisition_no', 'description',
        'project__project_name', 'project__project_code',
        'requested_by__employee_full_name', 'requested_by__employee_id'
    )
    
    date_hierarchy = 'created_at'
    
    ordering = ('-created_at',)
    
    readonly_fields = (
        'id', 'total_amount', 'created_at', 'last_updated_at',
        'analytics_summary'
    )
    
    # Using raw_id_fields for reliable foreign key selection
    raw_id_fields = [
        'project', 'cost_center', 'from_store', 'to_store',
        'requested_by', 'created_by', 'last_updated_by', 'submitted_by'
    ]
    
    fieldsets = (
        ('Basic Information', {
            'fields': (
                'id', 'requisition_no', 'requisition_status', 'priority'
            )
        }),
        ('Project & Location', {
            'fields': (
                'project', 'cost_center', ('from_store', 'to_store')
            )
        }),
        ('Details', {
            'fields': ('description', 'remarks'),
            'classes': ('collapse',)
        }),
        ('Dates', {
            'fields': (
                ('required_by_date', 'expected_delivery_date'),
                ('created_at', 'last_updated_at'),
                ('submitted_at', 'requisition_approval_date')
            )
        }),
        ('People', {
            'fields': (
                ('requested_by', 'created_by'),
                ('submitted_by', 'last_updated_by','requisition_approved_by')
            )
        }),
        ('Purchase Order', {
            'fields': ('raised_for_purchase_order', 'purchase_order_no'),
            'classes': ('collapse',)
        }),
        ('Summary', {
            'fields': ('total_amount', 'analytics_summary')
        }),
    )
    
    inlines = [RequisitionLineItemInline]
    
    list_per_page = 25
    
    # Custom display methods
    def project_link(self, obj):
        if obj.project:
            url = reverse('admin:project_management_project_change', args=[obj.project.pk])
            return format_html('<a href="{}">{}</a>', url, obj.project.project_code)
        return '-'
    project_link.short_description = 'Project'
    project_link.admin_order_field = 'project__project_code'
    
    def status_badge(self, obj):
        colors = {
            'DRAFT': '#6c757d',
            'SUBMITTED': '#007bff',
            'APPROVED': '#28a745',
            'REJECTED': '#dc3545',
            'RECIEVED': '#17a2b8',
        }
        color = colors.get(obj.requisition_status, '#6c757d')
        return format_html(
            '<span style="background:{}; color:white; padding:3px 8px; '
            'border-radius:3px; font-size:11px;">{}</span>',
            color, obj.get_requisition_status_display()
        )
    status_badge.short_description = 'Status'
    status_badge.admin_order_field = 'requisition_status'
    
    def priority_badge(self, obj):
        colors = {
            'LOW': '#6c757d',
            'MEDIUM': '#ffc107',
            'HIGH': '#fd7e14',
            'URGENT': '#dc3545',
        }
        color = colors.get(obj.priority, '#6c757d')
        text_color = 'black' if obj.priority == 'MEDIUM' else 'white'
        return format_html(
            '<span style="background:{}; color:{}; padding:2px 6px; '
            'border-radius:3px; font-size:10px;">{}</span>',
            color, text_color, obj.get_priority_display()
        )
    priority_badge.short_description = 'Priority'
    priority_badge.admin_order_field = 'priority'
    
    def line_count(self, obj):
        count = getattr(obj, '_line_count', None)
        if count is None:
            count = obj.line_items.count()
        return count
    line_count.short_description = 'Items'
    
    def formatted_total(self, obj):
        amount = float(obj.total_amount or 0)
        return format_html('<strong>৳{}</strong>', f'{amount:,.3f}')
    formatted_total.short_description = 'Total'
    formatted_total.admin_order_field = 'total_amount'
    
    def analytics_summary(self, obj):
        if not obj.pk:
            return "Save to see analytics"
        
        line_items = obj.line_items.all()
        total_items = line_items.count()
        total_qty = line_items.aggregate(total=Sum('requisition_quantity'))['total'] or 0
        
        by_type = line_items.values('requisition_item_type').annotate(
            count=Count('id')
        ).order_by('-count')
        
        type_summary = ', '.join([f"{t['requisition_item_type']}: {t['count']}" for t in by_type])
        
        return format_html(
            '<div style="background:#6e9eeb; padding:10px; border-radius:5px;">'
            '<strong>Line Items:</strong> {} | '
            '<strong>Total Qty:</strong> {}<br>'
            '<strong>By Type:</strong> {}'
            '</div>',
            total_items, f'{float(total_qty):,.3f}', type_summary or 'N/A'
        )
    analytics_summary.short_description = 'Analytics'
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        qs = qs.select_related(
            'project', 'cost_center', 'from_store', 'to_store',
            'requested_by', 'created_by'
        ).annotate(_line_count=Count('line_items'))
        return qs
    
    actions = ['mark_as_approved', 'mark_as_rejected', 'recalculate_totals']
    
    @admin.action(description='Mark selected as Approved')
    def mark_as_approved(self, request, queryset):
        updated = queryset.filter(requisition_status='SUBMITTED').update(
            requisition_status='APPROVED',
            final_approval_at=timezone.now()
        )
        self.message_user(request, f'{updated} requisition(s) approved.')
    
    @admin.action(description='Mark selected as Rejected')
    def mark_as_rejected(self, request, queryset):
        updated = queryset.filter(requisition_status='SUBMITTED').update(
            requisition_status='REJECTED'
        )
        self.message_user(request, f'{updated} requisition(s) rejected.')
    
    @admin.action(description='Recalculate totals')
    def recalculate_totals(self, request, queryset):
        for req in queryset:
            req.calculate_total_amount()
        self.message_user(request, f'Recalculated totals for {queryset.count()} requisition(s).')

    def delete_model(self, request, obj):
        ERPSignatoryApproval.objects.filter(
            task_object_id=obj.id
        ).delete()
        super().delete_model(request, obj)


    def delete_queryset(self, request, queryset):

        for obj in queryset:
            ERPSignatoryApproval.objects.filter(
                task_object_id=obj.id
            ).delete()

        super().delete_queryset(request, queryset)


@admin.register(RequisitionLineItem)
class RequisitionLineItemAdmin(admin.ModelAdmin):
    """Admin for RequisitionLineItem - standalone management"""
    
    list_display = (
        'id', 'requisition_link', 'line_no', 'item_name',
        'requisition_item_type', 'requisition_quantity', 'unit',
        'unit_price', 'line_total', 'order_status', 'receive_status'
    )
    
    list_filter = (
        'requisition_item_type', 'order_status', 'receive_status',
        'requisition__requisition_status', 'requisition__project',
        'created_at'
    )
    
    search_fields = (
        'id',
        'requisition__requisition_no',
        'requisition_item__name', 'requisition_item__sku',
        'requisition_remarks'
    )
    
    ordering = ('-created_at', 'requisition', 'line_no')
    
    readonly_fields = ('id', 'line_total', 'created_at', 'updated_at')
    
    raw_id_fields = ['requisition', 'requisition_item', 'unit', 'project_work','boq_budgeting_line']
    
    fieldsets = (
        ('Requisition', {
            'fields': ('id', 'requisition', 'line_no', 'project_work','boq_budgeting_line')
        }),
        ('Item Details', {
            'fields': (
                'requisition_item', 'requisition_item_type',
                ('requisition_quantity', 'unit'),
                ('unit_price', 'line_total')
            )
        }),
        ('Tracking', {
            'fields': (
                ('ordered_quantity', 'order_status'),
                ('received_quantity', 'receive_status')
            )
        }),
        ('Budget Info', {
            'fields': (
                'total_committed_quantity_on_requisition_date',
                'remaining_quantity_on_requisition_date',
            ),
            'classes': ('collapse',)
        }),
        ('Additional', {
            'fields': ('requisition_remarks', 'specification'),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    list_per_page = 50
    
    def id_short(self, obj):
        return str(obj.id)[:8]
    id_short.short_description = 'ID'
    
    def requisition_link(self, obj):
        if obj.requisition:
            url = reverse('admin:requisition_management_requisition_change', args=[obj.requisition.pk])
            return format_html('<a href="{}">{}</a>', url, obj.requisition.requisition_no)
        return '-'
    requisition_link.short_description = 'Requisition'
    requisition_link.admin_order_field = 'requisition__requisition_no'
    
    def item_name(self, obj):
        if obj.requisition_item:
            return obj.requisition_item.name[:40]
        return '-'
    item_name.short_description = 'Item'
    item_name.admin_order_field = 'requisition_item__name'
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'requisition', 'requisition_item', 'unit', 'project_work',
            'boq_budgeting_line'
        )


class DailyRequisitionSummaryLineItemInline(admin.TabularInline):
    model = DailyRequisitionSummaryLineItem
    extra = 0
    readonly_fields = ("due",)
    fields = ("header_type", "requisition_line", "amount", "paid", "due", "approved_amount", "remarks", "added_by")
    raw_id_fields = ("requisition_line", "added_by")

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("requisition_line", "added_by")


@admin.register(DailyRequisitionSummaryHeader)
class DailyRequisitionSummaryHeaderAdmin(admin.ModelAdmin):
    list_display = (
        "id", "date", "project",
        "formatted_total", "formatted_paid", "formatted_due",
        "created_at","updated_at",
    )
    list_filter = ("date", "project")
    search_fields = ("project__project_name", "project__project_code", "particulars", "remarks")
    readonly_fields = ("total_requisition_amount", "alread_paid_amount", "total_requisition_due_amount")
    ordering = ("-date", "project")
    date_hierarchy = "date"
    raw_id_fields = ("project",)
    inlines = [DailyRequisitionSummaryLineItemInline]

    def formatted_total(self, obj):
        return format_html("<strong>৳{}</strong>", f"{float(obj.total_requisition_amount):,.3f}")
    formatted_total.short_description = "Total Amount"
    formatted_total.admin_order_field = "total_requisition_amount"

    def formatted_paid(self, obj):
        return format_html('<span style="color:#28a745;">৳{}</span>', f"{float(obj.alread_paid_amount):,.3f}")
    formatted_paid.short_description = "Paid"
    formatted_paid.admin_order_field = "alread_paid_amount"

    def formatted_due(self, obj):
        color = "#dc3545" if obj.total_requisition_due_amount > 0 else "#28a745"
        return format_html('<span style="color:{};">৳{}</span>', color, f"{float(obj.total_requisition_due_amount):,.3f}")
    formatted_due.short_description = "Due"
    formatted_due.admin_order_field = "total_requisition_due_amount"

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("project")


@admin.register(DailyRequisitionSummaryLineItem)
class DailyRequisitionSummaryLineItemAdmin(admin.ModelAdmin):
    list_display = (
        "id", "header_link", "header_type", "requisition_line",
        "amount", "paid", "due", "approved_amount", "added_by",
        "created_at","updated_at"
    )
    list_filter = ("header_type", "summary_header__date", "summary_header__project")
    search_fields = (
        "requisition_line__line_no",
        "summary_header__project__project_name",
        "remarks",
        "added_by__employee_full_name",
        "added_by__employee_id",
    )
    readonly_fields = ("due",)
    ordering = ("-summary_header__date", "header_type")
    raw_id_fields = ("summary_header", "requisition_line", "added_by")

    def header_link(self, obj):
        url = reverse("admin:requisition_summary_dailyrequisitionsummaryheader_change", args=[obj.summary_header_id])
        return format_html('<a href="{}">{}</a>', url, obj.summary_header)
    header_link.short_description = "Summary Header"
    header_link.admin_order_field = "summary_header"

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            "summary_header__project", "requisition_line", "added_by"
        )