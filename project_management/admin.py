from django.contrib import admin
from django.utils.html import format_html
from django.db.models import Count
from .models import ProjectType, Project, ProjectWorks


@admin.register(ProjectType)
class ProjectTypeAdmin(admin.ModelAdmin):
    list_display = ('type_name', 'company_display', 'id', 'project_count')
    list_filter = ('company', 'company__health')
    search_fields = ('type_name', 'company__company_name', 'id')
    readonly_fields = ('id',)
    autocomplete_fields = ['company']
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('id', 'type_name')
        }),
        ('Company Reference', {
            'fields': ('company',)
        }),
    )
    
    def company_display(self, obj):
        """Display company name with health status"""
        if obj.company:
            color = 'green' if obj.company.health == 'active' else 'red'
            return format_html(
                '<span style="color: {};">{}</span>',
                color,
                obj.company.company_name or 'Unknown'
            )
        return '-'
    company_display.short_description = 'Company'
    company_display.admin_order_field = 'company__company_name'
    
    def project_count(self, obj):
        """Count projects using this type"""
        count = obj.project_set.count()
        return format_html('<strong>{}</strong>', count)
    project_count.short_description = 'Projects'
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related('company').annotate(
            _project_count=Count('project')
        )


class ProjectWorksInline(admin.TabularInline):
    model = ProjectWorks
    extra = 1
    fields = ('project_work_id', 'project_work_name', 'project_work_status', 
              'parent_work', 'expected_delivery_date')
    readonly_fields = ('project_work_id', 'created_at')
    autocomplete_fields = ['parent_work']
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related('parent_work')


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = (
        'project_code', 'project_name', 'short_name', 'project_type',
        'manager', 'project_value', 
        'works_count', 'created_at'
    )
    list_filter = (
        'project_type', 'project_type__company', 'created_at',
        'project_location__country'
    )
    search_fields = (
        'project_code', 'project_name', 'short_name',
        'project_type__type_name', 'project_location__location_name',
        'manager__employee_full_name'
    )
    readonly_fields = ('created_at', 'updated_at')
    autocomplete_fields = ['project_type', 'project_location', 'manager']
    inlines = [ProjectWorksInline]
    
    fieldsets = (
        ('Project Code (Auto-generated)', {
            'fields': ('project_code',),
            'description': 'This code is auto-generated based on project details.'
        }),
        ('Basic Information', {
            'fields': ('project_name', 'short_name', 'project_type')
        }),
        ('Location & Management', {
            'fields': ('project_location', 'manager')
        }),
        ('Financial', {
            'fields': ('project_value',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    actions = ['regenerate_project_codes', 'export_project_summary']
    
    def project_type_display(self, obj):
        """Display project type with company"""
        return f"{obj.project_type.type_name} ({obj.project_type.company.company_name})"
    project_type_display.short_description = 'Project Type'
    project_type_display.admin_order_field = 'project_type__type_name'
    
    def location_display(self, obj):
        """Display location name"""
        if obj.project_location:
            return f"{obj.project_location.location_name} ({obj.project_location.reference_id})"
        return format_html('<em style="color: gray;">No Location</em>')
    location_display.short_description = 'Location'
    location_display.admin_order_field = 'project_location__location_name'
    
    def manager_display(self, obj):
        """Display manager name with status"""
        if obj.manager:
            color = 'green' if obj.manager.health == 'active' else 'red'
            return format_html(
                '<span style="color: {};">{}</span>',
                color,
                obj.manager.employee_full_name
            )
        return format_html('<em style="color: gray;">No Manager</em>')
    manager_display.short_description = 'Manager'
    manager_display.admin_order_field = 'manager__employee_full_name'
    
    def project_value_display(self, obj):
        """Display project value formatted"""
        return format_html('<strong>{{obj.project_value}}</strong>')
    project_value_display.short_description = 'Project Value'
    project_value_display.admin_order_field = 'project_value'
    
    def works_count(self, obj):
        """Count of works under this project"""
        count = obj.works.count()
        color = 'green' if count > 0 else 'gray'
        return format_html('<span style="color: {};">{}</span>', color, count)
    works_count.short_description = 'Works'
    
    def regenerate_project_codes(self, request, queryset):
        """Custom action to regenerate project codes"""
        updated = 0
        for project in queryset:
            old_code = project.project_code
            new_code = project.generate_project_code()
            if old_code != new_code:
                project.project_code = new_code
                project.save()
                updated += 1
        
        self.message_user(
            request,
            f"Successfully regenerated {updated} project code(s)."
        )
    regenerate_project_codes.short_description = "Regenerate project codes"
    
    def export_project_summary(self, request, queryset):
        """Custom action placeholder for export"""
        self.message_user(
            request,
            f"Export functionality for {queryset.count()} project(s) - to be implemented."
        )
    export_project_summary.short_description = "Export project summary"
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related(
            'project_type', 
            'project_type__company',
            'project_location', 
            'manager'
        ).prefetch_related('works')


@admin.register(ProjectWorks)
class ProjectWorksAdmin(admin.ModelAdmin):
    list_display = (
        'project_work_id', 'project_work_name', 'project_display',
        'status_display', 'parent_work_display', 'created_at',
        'expected_delivery_date', 'is_overdue'
    )
    list_filter = (
        'project_work_status', 'created_at', 'expected_delivery_date',
        'project__project_type'
    )
    search_fields = (
        'project_work_id', 'project_work_name',
        'project__project_name', 'project__project_code'
    )
    readonly_fields = ('project_work_id', 'created_at')
    autocomplete_fields = ['project', 'parent_work']
    date_hierarchy = 'created_at'
    
    fieldsets = (
        ('Work ID (Auto-generated)', {
            'fields': ('project_work_id',),
            'description': 'This ID is auto-generated based on work name and project.'
        }),
        ('Basic Information', {
            'fields': ('project_work_name', 'project', 'parent_work')
        }),
        ('Status & Timeline', {
            'fields': ('project_work_status', 'expected_delivery_date')
        }),
        ('Timestamps', {
            'fields': ('created_at',),
            'classes': ('collapse',)
        }),
    )
    
    actions = ['mark_as_completed', 'mark_as_in_progress', 'regenerate_work_ids']
    
    def project_display(self, obj):
        """Display project name with code"""
        return f"{obj.project.project_name} ({obj.project.project_code})"
    project_display.short_description = 'Project'
    project_display.admin_order_field = 'project__project_name'
    
    def status_display(self, obj):
        """Display status with color coding"""
        status_colors = {
            'pending': 'gray',
            'planned': 'blue',
            'in_progress': 'orange',
            'paused': 'purple',
            'delayed': 'red',
            'cancelled': 'darkred',
            'completed': 'green',
            'closed': 'darkgreen'
        }
        color = status_colors.get(obj.project_work_status, 'black')
        return format_html(
            '<span style="color: {}; font-weight: bold;">{}</span>',
            color,
            obj.get_project_work_status_display()
        )
    status_display.short_description = 'Status'
    status_display.admin_order_field = 'project_work_status'
    
    def parent_work_display(self, obj):
        """Display parent work if exists"""
        if obj.parent_work:
            return f"{obj.parent_work.project_work_name} ({obj.parent_work.project_work_id})"
        return format_html('<em style="color: gray;">No Parent</em>')
    parent_work_display.short_description = 'Parent Work'
    parent_work_display.admin_order_field = 'parent_work__project_work_name'
    
    def is_overdue(self, obj):
        """Check if work is overdue"""
        if obj.expected_delivery_date:
            from django.utils import timezone
            today = timezone.now().date()
            if obj.expected_delivery_date < today and obj.project_work_status not in ['completed', 'closed', 'cancelled']:
                return format_html('<span style="color: red;">⚠ OVERDUE</span>')
            return format_html('<span style="color: green;">✓ On Track</span>')
        return '-'
    is_overdue.short_description = 'Delivery Status'
    
    def mark_as_completed(self, request, queryset):
        """Mark selected works as completed"""
        updated = queryset.update(project_work_status='completed')
        self.message_user(request, f"{updated} work(s) marked as completed.")
    mark_as_completed.short_description = "Mark as Completed"
    
    def mark_as_in_progress(self, request, queryset):
        """Mark selected works as in progress"""
        updated = queryset.update(project_work_status='in_progress')
        self.message_user(request, f"{updated} work(s) marked as in progress.")
    mark_as_in_progress.short_description = "Mark as In Progress"
    
    def regenerate_work_ids(self, request, queryset):
        """Custom action to regenerate work IDs"""
        updated = 0
        for work in queryset:
            old_id = work.project_work_id
            new_id = work.generate_work_id()
            if old_id != new_id:
                work.project_work_id = new_id
                work.save()
                updated += 1
        
        self.message_user(
            request,
            f"Successfully regenerated {updated} work ID(s)."
        )
    regenerate_work_ids.short_description = "Regenerate work IDs"
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related('project', 'parent_work')

from django.contrib import admin
from django.utils.html import format_html
from django.urls import reverse
from django.db import models
from django.db.models import Sum, Count, DecimalField
from django.db.models.functions import Coalesce
from .boq_management.models import BOQHeader, BOQHeaderLineItem


# ==================== Inline Admin for Line Items ====================

class BOQHeaderLineItemInline(admin.TabularInline):
    """Inline admin for BOQ Header Line Items"""
    model = BOQHeaderLineItem
    extra = 1
    fields = [
        'work_breakdown', 'description', 'unit', 
        'quantity', 'rate', 'estimated_cost'
    ]
    readonly_fields = []
    
    # Show 10 items per page in inline
    max_num = 100
    
    def get_readonly_fields(self, request, obj=None):
        """Make estimated_cost readonly if it's auto-calculated"""
        # If you want estimated_cost to be calculated automatically,
        # uncomment the line below
        # return ['estimated_cost']
        return []


# ==================== BOQ Header Admin ====================

@admin.register(BOQHeader)
class BOQHeaderAdmin(admin.ModelAdmin):
    """Admin configuration for BOQ Header"""
    
    # List display
    list_display = [
        'code',
        'title',
        'project_link',
        'project_work_link',
        'version',
        'status_badge',
        'line_items_count',
        'total_estimated_cost',
        'created_at',
    ]
    
    # List filters
    list_filter = [
        'status',
        'version',
        'created_at',
        'updated_at',
        ('project', admin.RelatedOnlyFieldListFilter),
        ('project_work', admin.RelatedOnlyFieldListFilter),
    ]
    
    # Search fields
    search_fields = [
        'code',
        'title',
        'project__project_code',
        'project__project_name',
        'project_work__project_work_id',
        'project_work__project_work_name',
    ]
    
    # Readonly fields
    readonly_fields = [
        'code',
        'created_at',
        'updated_at',
        'total_line_items',
        'total_quantity_summary',
        'total_cost_summary',
    ]
    
    # Ordering
    ordering = ['-created_at', 'code']
    
    # Date hierarchy
    date_hierarchy = 'created_at'
    
    # Items per page
    list_per_page = 25
    
    # Fields to display in detail view
    fieldsets = (
        ('BOQ Information', {
            'fields': (
                'code',
                'title',
                'version',
                'status',
            )
        }),
        ('Project Details', {
            'fields': (
                'project',
                'project_work',
            )
        }),
        ('Summary Information', {
            'fields': (
                'total_line_items',
                'total_quantity_summary',
                'total_cost_summary',
            ),
            'classes': ('collapse',),
            'description': 'Calculated summary from line items'
        }),
        ('Timestamps', {
            'fields': (
                'created_at',
                'updated_at',
            ),
            'classes': ('collapse',),
        }),
    )
    
    # Inline models
    inlines = [BOQHeaderLineItemInline]
    
    # Actions
    actions = [
        'approve_boqs',
        'set_to_pending',
        'set_to_draft',
        'duplicate_boq',
    ]
    
    # ==================== Custom Methods ====================
    
    def project_link(self, obj):
        """Display project as clickable link"""
        if obj.project:
            url = reverse('admin:project_management_project_change', args=[obj.project.pk])
            return format_html(
                '<a href="{}">{}</a>',
                url,
                obj.project.project_code
            )
        return '-'
    project_link.short_description = 'Project'
    project_link.admin_order_field = 'project__project_code'
    
    def project_work_link(self, obj):
        """Display project work as clickable link"""
        if obj.project_work:
            url = reverse('admin:project_management_projectworks_change', args=[obj.project_work.pk])
            return format_html(
                '<a href="{}">{}</a>',
                url,
                obj.project_work.project_work_id
            )
        return '-'
    project_work_link.short_description = 'Project Work'
    project_work_link.admin_order_field = 'project_work__project_work_id'
    
    def status_badge(self, obj):
        """Display status with colored badge"""
        colors = {
            'draft': '#6c757d',      # Gray
            'pending': '#ffc107',    # Yellow
            'approved': '#28a745',   # Green
        }
        return format_html(
            '<span style="background-color: {}; color: white; padding: 3px 10px; '
            'border-radius: 3px; font-weight: bold;">{}</span>',
            colors.get(obj.status, '#6c757d'),
            obj.get_status_display()
        )
    status_badge.short_description = 'Status'
    status_badge.admin_order_field = 'status'
    
    def line_items_count(self, obj):
        """Count of line items"""
        count = obj.boqheaderlineitem_set.count()
        return format_html('<strong>{}</strong>', count)
    line_items_count.short_description = 'Line Items'
    
    def total_estimated_cost(self, obj):
        total = obj.boqheaderlineitem_set.aggregate(
            total=Coalesce(Sum('estimated_cost'), 0, output_field=DecimalField(max_digits=18, decimal_places=2))
        )['total']

        return format_html("<strong>৳ {}</strong>", "{:,.2f}".format(total))
    total_estimated_cost.short_description = 'Total Cost'
    
    def total_line_items(self, obj):
        """Total line items count for detail view"""
        if obj.pk:
            count = obj.boqheaderlineitem_set.count()
            return f"{count} line item(s)"
        return "Save to see line items"
    total_line_items.short_description = 'Total Line Items'
    
    def total_quantity_summary(self, obj):
        """Summary of quantities by unit"""
        if obj.pk:
            items = obj.boqheaderlineitem_set.values(
                'unit__name'
            ).annotate(
                total_qty=Sum('quantity')
            ).order_by('unit__name')
            
            if items:
                summary = []
                for item in items:
                    unit = item['unit__name'] or 'N/A'
                    qty = item['total_qty'] or 0
                    summary.append(f"{qty:,.4f} {unit}")
                return " | ".join(summary)
            return "No quantities"
        return "Save to see quantities"
    total_quantity_summary.short_description = 'Quantity Summary'
    
    def total_cost_summary(self, obj):
        """Total cost summary"""
        if obj.pk:
            total = obj.boqheaderlineitem_set.aggregate(
                total=Sum('estimated_cost')
            )['total'] or 0
            return f"৳ {total:,.2f}"
        return "Save to see cost"
    total_cost_summary.short_description = 'Total Estimated Cost'
    
    # ==================== Custom Actions ====================
    
    @admin.action(description='Approve selected BOQs')
    def approve_boqs(self, request, queryset):
        """Approve selected BOQs"""
        updated = queryset.filter(status='pending').update(status='approved')
        self.message_user(
            request,
            f'{updated} BOQ(s) approved successfully.',
            level='success'
        )
    
    @admin.action(description='Set to Pending')
    def set_to_pending(self, request, queryset):
        """Set BOQs to pending status"""
        updated = queryset.filter(status='draft').update(status='pending')
        self.message_user(
            request,
            f'{updated} BOQ(s) set to pending.',
            level='success'
        )
    
    @admin.action(description='Set to Draft')
    def set_to_draft(self, request, queryset):
        """Set BOQs to draft status"""
        updated = queryset.filter(status__in=['draft', 'pending']).update(status='draft')
        self.message_user(
            request,
            f'{updated} BOQ(s) set to draft.',
            level='success'
        )
    
    @admin.action(description='Duplicate selected BOQ')
    def duplicate_boq(self, request, queryset):
        """Duplicate selected BOQs with new version"""
        count = 0
        for boq in queryset:
            # Get the next version number
            max_version = BOQHeader.objects.filter(
                project=boq.project,
                project_work=boq.project_work
            ).aggregate(max_version=models.Max('version'))['max_version'] or 0
            
            # Get all line items
            line_items = list(boq.boqheaderlineitem_set.all())
            
            # Create duplicate
            boq.pk = None
            boq.code = None  # Will be auto-generated
            boq.version = max_version + 1
            boq.status = 'draft'
            boq.save()
            
            # Duplicate line items
            for item in line_items:
                item.pk = None
                item.boq_header = boq
                item.save()
            
            count += 1
        
        self.message_user(
            request,
            f'{count} BOQ(s) duplicated successfully with new version.',
            level='success'
        )
    
    # ==================== Other Customizations ====================
    
    def get_queryset(self, request):
        """Optimize queryset with select_related"""
        qs = super().get_queryset(request)
        return qs.select_related(
            'project',
            'project_work',
            'project__project_type',
            'project__project_location',
        ).prefetch_related(
            'boqheaderlineitem_set',
            'boqheaderlineitem_set__unit',
            'boqheaderlineitem_set__work_breakdown',
        )
    
    def has_delete_permission(self, request, obj=None):
        """Prevent deletion of approved BOQs"""
        if obj and obj.status == 'approved':
            return False
        return super().has_delete_permission(request, obj)
    
    def save_model(self, request, obj, form, change):
        """Custom save logic"""
        super().save_model(request, obj, form, change)
        
        # Add success message with code
        if not change:
            self.message_user(
                request,
                f'BOQ Header "{obj.code}" created successfully.',
                level='success'
            )


# ==================== BOQ Header Line Item Admin ====================

@admin.register(BOQHeaderLineItem)
class BOQHeaderLineItemAdmin(admin.ModelAdmin):
    """Admin configuration for BOQ Header Line Items"""
    
    # List display
    list_display = [
        'id',
        'boq_header_link',
        'work_breakdown_link',
        'description_short',
        'unit',
        'quantity',
        'rate',
        'estimated_cost',
    ]
    
    # List filters
    list_filter = [
        ('boq_header', admin.RelatedOnlyFieldListFilter),
        ('work_breakdown', admin.RelatedOnlyFieldListFilter),
        ('unit', admin.RelatedOnlyFieldListFilter),
    ]
    
    # Search fields
    search_fields = [
        'description',
        'boq_header__code',
        'boq_header__title',
        'work_breakdown__code',
        'work_breakdown__name',
    ]
    
    # Readonly fields
    readonly_fields = [
        'calculated_cost',
    ]
    
    # Ordering
    ordering = ['boq_header', 'id']
    
    # Items per page
    list_per_page = 50
    
    # Fields to display in detail view
    fieldsets = (
        ('BOQ Reference', {
            'fields': (
                'boq_header',
                'work_breakdown',
            )
        }),
        ('Item Details', {
            'fields': (
                'description',
                'unit',
            )
        }),
        ('Quantities and Costs', {
            'fields': (
                'quantity',
                'rate',
                'estimated_cost',
                'calculated_cost',
            )
        }),
    )
    
    # ==================== Custom Methods ====================
    
    def boq_header_link(self, obj):
        """Display BOQ Header as clickable link"""
        if obj.boq_header:
            url = reverse('admin:boq_management_boqheader_change', args=[obj.boq_header.pk])
            return format_html(
                '<a href="{}">{}</a>',
                url,
                obj.boq_header.code
            )
        return '-'
    boq_header_link.short_description = 'BOQ Header'
    boq_header_link.admin_order_field = 'boq_header__code'
    
    def work_breakdown_link(self, obj):
        """Display Work Breakdown as clickable link"""
        if obj.work_breakdown:
            # Adjust the app name if WorkBreakdown is in a different app
            url = reverse('admin:project_management_workbreakdown_change', args=[obj.work_breakdown.pk])
            return format_html(
                '<a href="{}">{}</a>',
                url,
                obj.work_breakdown.code
            )
        return '-'
    work_breakdown_link.short_description = 'Work Breakdown'
    work_breakdown_link.admin_order_field = 'work_breakdown__code'
    
    def description_short(self, obj):
        """Truncated description for list view"""
        if obj.description:
            if len(obj.description) > 50:
                return f"{obj.description[:50]}..."
            return obj.description
        return '-'
    description_short.short_description = 'Description'
    
    def calculated_cost(self, obj):
        """Calculate cost from quantity × rate"""
        if obj.quantity and obj.rate:
            calc = obj.quantity * obj.rate
            return format_html(
                '৳ {:,.2f} <span style="color: gray;">(Qty × Rate)</span>',
                calc
            )
        return '-'
    calculated_cost.short_description = 'Calculated Cost'
    
    # ==================== Other Customizations ====================
    
    def get_queryset(self, request):
        """Optimize queryset"""
        qs = super().get_queryset(request)
        return qs.select_related(
            'boq_header',
            'work_breakdown',
            'unit',
        )
    
    def save_model(self, request, obj, form, change):
        """Auto-calculate estimated_cost if needed"""
        # Uncomment if you want to auto-calculate estimated_cost
        # if obj.quantity and obj.rate:
        #     obj.estimated_cost = obj.quantity * obj.rate
        
        super().save_model(request, obj, form, change)