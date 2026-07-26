from django.contrib import admin
from django.utils.html import format_html
from django.urls import reverse
from django.db.models import Sum, Count, Q
from decimal import Decimal

# Import all models
from project_management.models import (
    ProjectType,
    Project,
    ProjectWorks,
    WorkType,
    WorkBreakdown
)
from project_management.boq_management.models import (
    BOQHeader,
    BOQHeaderLineItem
)
from project_management.budgeting_and_estimation.models import (
    BOQBudgetingHeader,
    BOQBudgetVersion,
    BOQBudgetingLine
)
from system_manager.signatory_layer.models import ERPSignatoryApproval


# ==================== PROJECT TYPE ADMIN ====================

@admin.register(ProjectType)
class ProjectTypeAdmin(admin.ModelAdmin):
    """Admin for Project Types"""
    
    list_display = ['id_short', 'type_name', 'company_name', 'projects_count','created_at']
    list_filter = [('company', admin.RelatedOnlyFieldListFilter)]
    search_fields = ['type_name', 'company__company_name']
    ordering = ['type_name']
    
    fieldsets = (
        ('Type Information', {
            'fields': ('type_name', 'company')
        }),
    )
    
    def id_short(self, obj):
        """Shortened UUID"""
        return str(obj.id)[:8] + '...'
    id_short.short_description = 'ID'
    
    def company_name(self, obj):
        """Company name"""
        return obj.company.company_name if obj.company else '-'
    company_name.short_description = 'Company'
    company_name.admin_order_field = 'company__company_name'
    
    def projects_count(self, obj):
        """Count of projects using this type"""
        count = obj.project_set.count()
        return format_html('<strong>{}</strong>', count)
    projects_count.short_description = 'Projects'
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related('company').prefetch_related('project_set')


# ==================== WORK TYPE ADMIN ====================

@admin.register(WorkType)
class WorkTypeAdmin(admin.ModelAdmin):
    """Admin for Work Types"""
    
    list_display = ['id', 'work_type', 'company_name', 'project_name','breakdowns_count']
    list_filter = [('company', admin.RelatedOnlyFieldListFilter)]
    search_fields = ['work_type', 'company__company_name']
    ordering = ['work_type']
    
    def company_name(self, obj):
        return obj.company.company_name if obj.company else '-'
    company_name.short_description = 'Company'

    def project_name(self, obj):
        return obj.project.project_name if obj.project else '-'
    project_name.short_description = 'Project'
    
    def breakdowns_count(self, obj):
        count = obj.workbreakdown_set.count()
        return format_html('<strong>{}</strong>', count)
    breakdowns_count.short_description = 'Breakdowns'
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related('company').prefetch_related('workbreakdown_set')


# ==================== WORK BREAKDOWN ADMIN ====================

@admin.register(WorkBreakdown)
class WorkBreakdownAdmin(admin.ModelAdmin):
    """Admin for Work Breakdown"""
    
    list_display = ['pk','code', 'name', 'work_type_name','parent']
    list_filter = [('work_type', admin.RelatedOnlyFieldListFilter)]
    search_fields = ['code', 'name', 'work_type__work_type']
    ordering = ['code']
    
    fieldsets = (
        ('Breakdown Information', {
            'fields': ('parent','work_type', 'code', 'name')
        }),
    )
    
    def work_type_name(self, obj):
        return obj.work_type.work_type if obj.work_type else '-'
    work_type_name.short_description = 'Work Type'
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related('work_type')


# ==================== PROJECT WORKS INLINE ====================

class ProjectWorksInline(admin.TabularInline):
    """Inline admin for Project Works"""
    model = ProjectWorks
    extra = 0
    fields = ['project_work_id', 'project_work_name', 'project_work_status', 'expected_delivery_date']
    readonly_fields = ['project_work_id']
    show_change_link = True


# ==================== PROJECT ADMIN ====================

@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    """Admin for Projects"""
    
    list_display = [
        'project_code',
        'project_name',
        'project_type_link',
        'manager_name',
        'location_name',
        'project_value_formatted',
        'works_count',
        'boq_count',
        'created_at',
    ]
    
    list_filter = [
        ('project_type', admin.RelatedOnlyFieldListFilter),
        ('project_location', admin.RelatedOnlyFieldListFilter),
        ('manager', admin.RelatedOnlyFieldListFilter),
        'created_at',
    ]
    
    search_fields = [
        'project_code',
        'project_name',
        'short_name',
        'project_type__type_name',
        'manager__employee_full_name',
    ]
    
    readonly_fields = ['created_at', 'updated_at']
    ordering = ['-created_at']
    date_hierarchy = 'created_at'
    list_per_page = 25
    
    fieldsets = (
        ('Project Information', {
            'fields': ('project_code', 'project_name', 'short_name')
        }),
        ('Classification', {
            'fields': ('project_type', 'project_location', 'manager')
        }),
        ('Financial', {
            'fields': ('project_value',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    inlines = [ProjectWorksInline]
    
    actions = ['export_project_summary']
    
    def project_type_link(self, obj):
        """Link to project type"""
        if obj.project_type:
            url = reverse('admin:project_management_projecttype_change', args=[obj.project_type.pk])
            return format_html('<a href="{}">{}</a>', url, obj.project_type.type_name)
        return '-'
    project_type_link.short_description = 'Type'
    
    def manager_name(self, obj):
        return obj.manager.employee_full_name if obj.manager else '-'
    manager_name.short_description = 'Manager'
    
    def location_name(self, obj):
        return obj.project_location.location_name if obj.project_location else '-'
    location_name.short_description = 'Location'
    
    def project_value_formatted(self, obj):
        if obj.project_value:
            formatted = f'৳ {obj.project_value:,.3f}'
            return format_html('<strong>{}</strong>', formatted)
        return '-'
    project_value_formatted.short_description = 'Value'
    
    def works_count(self, obj):
        count = obj.works.count()
        if count > 0:
            url = reverse('admin:project_management_projectworks_changelist') + f'?project__project_code__exact={obj.project_code}'
            return format_html('<a href="{}">{}</a>', url, count)
        return '0'
    works_count.short_description = 'Works'
    
    def boq_count(self, obj):
        count = obj.boq_headers.count()
        if count > 0:
            # Adjust app_label if BOQHeader is in different app
            url = reverse('admin:boq_management_boqheader_changelist') + f'?project__project_code__exact={obj.project_code}'
            return format_html('<a href="{}">{}</a>', url, count)
        return '0'
    boq_count.short_description = 'BOQs'
    
    @admin.action(description='Export project summary')
    def export_project_summary(self, request, queryset):
        """Export project summary"""
        self.message_user(request, f'{queryset.count()} project(s) selected for export.')
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related(
            'project_type',
            'project_location',
            'manager'
        ).prefetch_related('works', 'boq_headers')


# ==================== PROJECT WORKS ADMIN ====================

@admin.register(ProjectWorks)
class ProjectWorksAdmin(admin.ModelAdmin):
    """Admin for Project Works"""
    
    list_display = [
        'project_work_id',
        'project_work_name',
        'project_link',
        'status_badge',
        'parent_work_link',
        'sub_works_count',
        'boq_count',
        'expected_delivery_date',
        'created_at',
    ]
    
    list_filter = [
        'project_work_status',
        ('project', admin.RelatedOnlyFieldListFilter),
        'created_at',
        'expected_delivery_date',
    ]
    
    search_fields = [
        'project_work_id',
        'project_work_name',
        'project__project_code',
        'project__project_name',
    ]
    
    readonly_fields = ['created_at']
    ordering = ['-created_at']
    date_hierarchy = 'created_at'
    list_per_page = 50
    
    fieldsets = (
        ('Work Information', {
            'fields': ('project_work_id', 'project', 'project_work_name')
        }),
        ('Hierarchy', {
            'fields': ('parent_work',)
        }),
        ('Status & Dates', {
            'fields': ('project_work_status', 'created_at', 'expected_delivery_date')
        }),
    )
    
    actions = ['mark_completed', 'mark_in_progress', 'mark_paused']
    
    def project_link(self, obj):
        """Link to project"""
        if obj.project:
            url = reverse('admin:project_management_project_change', args=[obj.project.pk])
            return format_html('<a href="{}">{}</a>', url, obj.project.project_code)
        return '-'
    project_link.short_description = 'Project'
    
    def status_badge(self, obj):
        """Colored status badge"""
        colors = {
            'pending': '#6c757d',
            'planned': '#17a2b8',
            'in_progress': '#007bff',
            'paused': '#ffc107',
            'delayed': '#fd7e14',
            'cancelled': '#dc3545',
            'completed': '#28a745',
            'closed': '#343a40',
        }
        return format_html(
            '<span style="background-color: {}; color: white; padding: 3px 10px; '
            'border-radius: 3px; font-weight: bold;">{}</span>',
            colors.get(obj.project_work_status, '#6c757d'),
            obj.get_project_work_status_display()
        )
    status_badge.short_description = 'Status'
    
    def parent_work_link(self, obj):
        """Link to parent work"""
        if obj.parent_work:
            url = reverse('admin:project_management_projectworks_change', args=[obj.parent_work.pk])
            return format_html('<a href="{}">{}</a>', url, obj.parent_work.project_work_id)
        return '-'
    parent_work_link.short_description = 'Parent'
    
    def sub_works_count(self, obj):
        count = obj.sub_works.count()
        return format_html('<strong>{}</strong>', count)
    sub_works_count.short_description = 'Sub Works'
    
    def boq_count(self, obj):
        count = obj.boq_headers.count()
        if count > 0:
            url = reverse('admin:boq_management_boqheader_changelist') + f'?project_work__project_work_id__exact={obj.project_work_id}'
            return format_html('<a href="{}">{}</a>', url, count)
        return '0'
    boq_count.short_description = 'BOQs'
    
    @admin.action(description='Mark as Completed')
    def mark_completed(self, request, queryset):
        updated = queryset.update(project_work_status='completed')
        self.message_user(request, f'{updated} work(s) marked as completed.')
    
    @admin.action(description='Mark as In Progress')
    def mark_in_progress(self, request, queryset):
        updated = queryset.update(project_work_status='in_progress')
        self.message_user(request, f'{updated} work(s) marked as in progress.')
    
    @admin.action(description='Mark as Paused')
    def mark_paused(self, request, queryset):
        updated = queryset.update(project_work_status='paused')
        self.message_user(request, f'{updated} work(s) marked as paused.')
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related('project', 'parent_work').prefetch_related('sub_works', 'boq_headers')


# ==================== BOQ HEADER LINE ITEM INLINE ====================

class BOQHeaderLineItemInline(admin.TabularInline):
    """Inline for BOQ Line Items"""
    model = BOQHeaderLineItem
    extra = 1
    fields = ['work_breakdown', 'description', 'unit', 'quantity', 'rate', 'estimated_cost']
    max_num = 100


# ==================== BOQ HEADER ADMIN ====================

@admin.register(BOQHeader)
class BOQHeaderAdmin(admin.ModelAdmin):
    """Admin for BOQ Header"""
    
    list_display = [
        'pk',
        'code',
        'title',
        'project_link',
        'project_work_link',
        'status_badge',
        'line_items_count',
        'total_estimated_cost',
        'budget_count',
        'created_at',
    ]
    
    list_filter = [
        'status',
        'created_at',
        ('project', admin.RelatedOnlyFieldListFilter),
        ('project_work', admin.RelatedOnlyFieldListFilter),
    ]
    
    search_fields = [
        'code',
        'title',
        'project__project_code',
        'project__project_name',
        'project_work__project_work_id',
    ]
    
    readonly_fields = ['code', 'created_at', 'updated_at']
    ordering = ['-created_at']
    date_hierarchy = 'created_at'
    list_per_page = 25
    
    fieldsets = (
        ('BOQ Information', {
            'fields': ('code', 'title', 'status')
        }),
        ('Project Details', {
            'fields': ('project', 'project_work')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    inlines = [BOQHeaderLineItemInline]
    
    actions = ['approve_boqs', 'set_to_pending', 'set_to_draft', 'duplicate_boq']
    
    def project_link(self, obj):
        if obj.project:
            url = reverse('admin:project_management_project_change', args=[obj.project.pk])
            return format_html('<a href="{}">{}</a>', url, obj.project.project_code)
        return '-'
    project_link.short_description = 'Project'
    
    def project_work_link(self, obj):
        if obj.project_work:
            url = reverse('admin:project_management_projectworks_change', args=[obj.project_work.pk])
            return format_html('<a href="{}">{}</a>', url, obj.project_work.project_work_id)
        return '-'
    project_work_link.short_description = 'Work'
    
    def status_badge(self, obj):
        colors = {
            'draft': '#6c757d',
            'pending': '#ffc107',
            'approved': '#28a745',
        }
        return format_html(
            '<span style="background-color: {}; color: white; padding: 3px 10px; '
            'border-radius: 3px; font-weight: bold;">{}</span>',
            colors.get(obj.status, '#6c757d'),
            obj.get_status_display()
        )
    status_badge.short_description = 'Status'
    
    def line_items_count(self, obj):
        count = obj.boq_header_lineitems.count()
        return format_html('<strong>{}</strong>', count)
    line_items_count.short_description = 'Lines'
    
    def total_estimated_cost(self, obj):
        total = obj.boq_header_lineitems.aggregate(total=Sum('estimated_cost'))['total'] or 0
        formatted_total = f'৳ {total:,.3f}'
        return format_html('<strong>{}</strong>', formatted_total)
    total_estimated_cost.short_description = 'Total Cost'
    
    def budget_count(self, obj):
        count = BOQBudgetingHeader.objects.filter(
            boq_header_line__boq_header=obj
        ).count()
        if count > 0:
            url = (
                reverse('admin:budgeting_and_estimation_boqbudgetingheader_changelist')
                + f'?boq_header_line__boq_header__id__exact={obj.pk}'
            )
            return format_html('<a href="{}">{}</a>', url, count)
        return '0'
    budget_count.short_description = 'Budgets'
    
    @admin.action(description='Approve selected BOQs')
    def approve_boqs(self, request, queryset):
        updated = queryset.filter(status='pending').update(status='approved')
        self.message_user(request, f'{updated} BOQ(s) approved.')
    
    @admin.action(description='Set to Pending')
    def set_to_pending(self, request, queryset):
        updated = queryset.filter(status='draft').update(status='pending')
        self.message_user(request, f'{updated} BOQ(s) set to pending.')
    
    @admin.action(description='Set to Draft')
    def set_to_draft(self, request, queryset):
        updated = queryset.filter(status__in=['draft', 'pending']).update(status='draft')
        self.message_user(request, f'{updated} BOQ(s) set to draft.')
    
    @admin.action(description='Duplicate BOQ')
    def duplicate_boq(self, request, queryset):
        count = 0
        for boq in queryset:
            line_items = list(boq.boq_header_lineitems.all())
            boq.pk = None
            boq.code = None
            boq.status = 'draft'
            boq.save()
            
            for item in line_items:
                item.pk = None
                item.boq_header = boq
                item.save()
            count += 1
        
        self.message_user(request, f'{count} BOQ(s) duplicated.')
    
    def has_delete_permission(self, request, obj=None):
        if obj and obj.status == 'approved':
            return False
        return super().has_delete_permission(request, obj)
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related('project', 'project_work').prefetch_related('boq_header_lineitems', 'boq_header_lineitems__boqbudgetingheader_set')

# ==================== BOQ HEADER LINE ITEM ADMIN ====================

@admin.register(BOQHeaderLineItem)
class BOQHeaderLineItemAdmin(admin.ModelAdmin):
    """Admin for BOQ Line Items"""
    
    list_display = [
        'code',
        'boq_header_link',
        'work_breakdown_link',
        'description_short',
        'unit__name',
        'quantity',
        'rate',
        'estimated_cost_formatted',
    ]
    
    list_filter = [
        ('boq_header', admin.RelatedOnlyFieldListFilter),
        ('work_breakdown', admin.RelatedOnlyFieldListFilter),
        ('unit', admin.RelatedOnlyFieldListFilter),
    ]
    
    search_fields = [
        'description',
        'boq_header__code',
        'work_breakdown__code',
    ]
    
    ordering = ['boq_header', 'id']
    list_per_page = 50
    
    def boq_header_link(self, obj):
        if obj.boq_header:
            url = reverse('admin:boq_management_boqheader_change', args=[obj.boq_header.pk])
            return format_html('<a href="{}">{}</a>', url, obj.boq_header.code)
        return '-'
    boq_header_link.short_description = 'BOQ'
    
    def work_breakdown_link(self, obj):
        if obj.work_breakdown:
            url = reverse('admin:project_management_workbreakdown_change', args=[obj.work_breakdown.pk])
            return format_html('<a href="{}">{}</a>', url, obj.work_breakdown.code)
        return '-'
    work_breakdown_link.short_description = 'Breakdown'
    
    def description_short(self, obj):
        if obj.description and len(obj.description) > 50:
            return f"{obj.description[:50]}..."
        return obj.description or '-'
    description_short.short_description = 'Description'
    
    def unit_name(self, obj):
        return obj.unit.unit_name if obj.unit else '-'
    unit_name.short_description = 'Unit'
    
    def estimated_cost_formatted(self, obj):
        formatted = f'৳ {obj.estimated_cost:,.3f}'
        return format_html('<strong>{}</strong>', formatted)
    estimated_cost_formatted.short_description = 'Cost'
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related('boq_header', 'work_breakdown', 'unit')


# ==================== BOQ BUDGET VERSION INLINE ====================

class BOQBudgetVersionInline(admin.TabularInline):
    """Inline for Budget Versions"""
    model = BOQBudgetVersion
    extra = 0
    fields = ['version_status','version_no', 'description', 'created_by', 'created_at']
    readonly_fields = ['created_at']


# ==================== BOQ BUDGETING LINE INLINE ====================

class BOQBudgetingLineInline(admin.TabularInline):
    """Inline for Budget Lines"""
    model = BOQBudgetingLine
    extra = 1
    fields = ['version_id', 'boq_item', 'planned_quantity', 'unit', 'planned_rate', 'planned_cost', 'consumption']
    autocomplete_fields = ['boq_item']
    max_num = 200


# ==================== BOQ BUDGETING HEADER ADMIN ====================

@admin.register(BOQBudgetingHeader)
class BOQBudgetingHeaderAdmin(admin.ModelAdmin):
    """Admin for BOQ Budgeting Header"""
    
    list_display = [
        'id_short',
        'title',
        'boq_header_line_link',
        'project_info',
        'status_badge',
        'versions_count',
        'lines_count',
        'total_planned_cost',
        'vat',
        'created_by_name',
        'created_at',
    ]
    
    list_filter = [
        'status',
        'created_at',
        ('boq_header_line', admin.RelatedOnlyFieldListFilter),
        ('created_by', admin.RelatedOnlyFieldListFilter),
    ]
    
    search_fields = [
        'id',
        'title',
        'boq_header_line__boq_header__code',
        'boq_header_line__boq_header__project__project_code',
        'created_by__employee_full_name',
    ]
    
    readonly_fields = ['id', 'created_at']
    ordering = ['-created_at']
    date_hierarchy = 'created_at'
    list_per_page = 25
    
    fieldsets = (
        ('Budget Information', {
            'fields': ('id', 'boq_header_line', 'title', 'status')
        }),
        ('Creator', {
            'fields': ('created_by', 'created_at')
        }),
    )
    
    inlines = [BOQBudgetVersionInline, BOQBudgetingLineInline]
    
    actions = ['approve_budgets', 'submit_budgets', 'reject_budgets', 'set_to_draft']
    
    def id_short(self, obj):
        return str(obj.id)[:8] + '...'
    id_short.short_description = 'ID'
    
    def boq_header_line_link(self, obj):
        if obj.boq_header_line:
            url = reverse('admin:boq_management_boqheader_change', args=[obj.boq_header_line.boq_header.pk])
            return format_html('<a href="{}">{}</a>', url, obj.boq_header_line.boq_header.code)
        return '-'
    boq_header_line_link.short_description = 'BOQ'
    
    def project_info(self, obj):
        if obj.boq_header_line and obj.boq_header_line.boq_header.project:
            project = obj.boq_header_line.boq_header.project
            return format_html('<span title="{}">{}</span>', project.project_name, project.project_code)
        return '-'
    project_info.short_description = 'Project'
    
    def status_badge(self, obj):
        colors = {
            'draft': '#6c757d',
            'submitted': '#007bff',
            'approved': '#28a745',
            'rejected': '#dc3545',
        }
        return format_html(
            '<span style="background-color: {}; color: white; padding: 3px 10px; '
            'border-radius: 3px; font-weight: bold;">{}</span>',
            colors.get(obj.status, '#6c757d'),
            obj.get_status_display()
        )
    status_badge.short_description = 'Status'
    
    def versions_count(self, obj):
        count = obj.boq_budget_versions.count()
        return format_html('<strong>{}</strong>', count)
    versions_count.short_description = 'Versions'
    
    def lines_count(self, obj):
        count = obj.boq_budgeting_header.count()
        return format_html('<strong>{}</strong>', count)
    lines_count.short_description = 'Lines'
    
    def total_planned_cost(self, obj):
        total = obj.boq_budgeting_header.aggregate(total=Sum('planned_cost'))['total'] or 0
        formatted_total = f'৳ {total:,.3f}'
        return format_html('<strong>{}</strong>', formatted_total)
    total_planned_cost.short_description = 'Total Cost'
    
    def created_by_name(self, obj):
        return obj.created_by.employee_full_name if obj.created_by else '-'
    created_by_name.short_description = 'Created By'
    
    @admin.action(description='Approve budgets')
    def approve_budgets(self, request, queryset):
        updated = queryset.filter(status='submitted').update(status='approved')
        self.message_user(request, f'{updated} budget(s) approved.')
    
    @admin.action(description='Submit budgets')
    def submit_budgets(self, request, queryset):
        updated = queryset.filter(status='draft').update(status='submitted')
        self.message_user(request, f'{updated} budget(s) submitted.')
    
    @admin.action(description='Reject budgets')
    def reject_budgets(self, request, queryset):
        updated = queryset.filter(status='submitted').update(status='rejected')
        self.message_user(request, f'{updated} budget(s) rejected.')
    
    @admin.action(description='Set to Draft')
    def set_to_draft(self, request, queryset):
        updated = queryset.filter(Q(status='draft') | Q(status='rejected')).update(status='draft')
        self.message_user(request, f'{updated} budget(s) set to draft.')
    
    def has_delete_permission(self, request, obj=None):
        if obj and obj.status == 'approved':
            return False
        return super().has_delete_permission(request, obj)
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related(
            'boq_header_line',
            'boq_header_line__boq_header__project',
            'created_by'
        ).prefetch_related('boq_budget_versions', 'boq_budgeting_header')


# ==================== BOQ BUDGET VERSION ADMIN ====================

@admin.register(BOQBudgetVersion)
class BOQBudgetVersionAdmin(admin.ModelAdmin):
    """Admin for Budget Version"""
    
    list_display = ['id', 'budget_header_link', 'version_status','version_no', 'description_short', 'created_by_name', 'created_at']
    list_filter = ['version_no', 'created_at', ('budget_header', admin.RelatedOnlyFieldListFilter)]
    search_fields = ['budget_header__id','budget_header__title', 'description']
    ordering = ['-created_at', '-version_no']
    readonly_fields = ['created_at']
    
    def budget_header_link(self, obj):
        if obj.budget_header:
            url = reverse('admin:budgeting_and_estimation_boqbudgetingheader_change', args=[obj.budget_header.pk])
            return format_html('<a href="{}">{}</a>', url, str(obj.budget_header.id)[:8] + '...')
        return '-'
    
    def description_short(self, obj):
        if obj.description and len(obj.description) > 50:
            return f"{obj.description[:50]}..."
        return obj.description or '-'
    description_short.short_description = 'Description'
    
    def created_by_name(self, obj):
        return obj.created_by.employee_full_name if obj.created_by else '-'
    created_by_name.short_description = 'Created By'
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related('budget_header', 'created_by')
    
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


# ==================== BOQ BUDGETING LINE ADMIN ====================

@admin.register(BOQBudgetingLine)
class BOQBudgetingLineAdmin(admin.ModelAdmin):
    """Admin for Budgeting Line"""
    
    list_display = [
        'id_short',
        'budget_header_link',
        'version_link',
        'item_name',
        'planned_quantity',
        'unit__name',
        'planned_rate',
        'planned_cost_formatted',
        'consumption',
        'consumption_percentage',
    ]
    
    list_filter = [
        ('boq_budgeting_header', admin.RelatedOnlyFieldListFilter),
        ('version_id', admin.RelatedOnlyFieldListFilter),
        ('boq_item', admin.RelatedOnlyFieldListFilter),
    ]
    
    search_fields = ['boq_budgeting_header__id','boq_item__name', 'boq_budgeting_header__title']
    ordering = ['-boq_item__sub_category__category__category_priority']
    readonly_fields = ['id']
    autocomplete_fields = ['boq_item']
    list_per_page = 50
    
    def id_short(self, obj):
        return str(obj.id)[:8] + '...'
    id_short.short_description = 'ID'
    
    def budget_header_link(self, obj):
        if obj.boq_budgeting_header:
            url = reverse('admin:budgeting_and_estimation_boqbudgetingheader_change', args=[obj.boq_budgeting_header.pk])
            return format_html('<a href="{}">{}</a>', url, str(obj.boq_budgeting_header.id)[:8] + '...')
        return '-'
    budget_header_link.short_description = 'Budget'
    
    def version_link(self, obj):
        if obj.version_id:
            url = reverse('admin:budgeting_and_estimation_boqbudgetingheader_change', args=[obj.version_id.pk])
            return format_html('<a href="{}">V{}</a>', url, obj.version_id.version_no)
        return '-'
    version_link.short_description = 'Version'
    
    def item_name(self, obj):
        return obj.boq_item.name if obj.boq_item else '-'
    item_name.short_description = 'Item'
    
    def unit_name(self, obj):
        return obj.unit.unit_name if obj.unit else '-'
    unit_name.short_description = 'Unit'
    
    def planned_cost_formatted(self, obj):
        formatted = f'৳ {obj.planned_cost:,.3f}'
        return format_html('<strong>{}</strong>', formatted)
    planned_cost_formatted.short_description = 'Cost'
    
    def consumption_percentage(self, obj):
        """Calculate consumption percentage"""
        if obj.planned_quantity and obj.planned_quantity > 0:
            percentage = (obj.consumption / obj.planned_quantity) * 100
            color = 'green' if percentage <= 100 else 'red'
            return format_html(
                '<span style="color: {};">{}%</span>',
                color,
                f'{percentage:.2f}'  # Format the number first
            )
        return '-'
        
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related(
            'boq_budgeting_header',
            'version_id',
            'boq_item',
            'unit'
        )