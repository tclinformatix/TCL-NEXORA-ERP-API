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
        'project_code', 'project_name', 'short_name', 'project_type_display',
        'location_display', 'manager_display', 'project_value_display', 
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
    readonly_fields = ('project_code', 'created_at', 'updated_at')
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
        return format_html('<strong>${:,.2f}</strong>', obj.project_value)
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