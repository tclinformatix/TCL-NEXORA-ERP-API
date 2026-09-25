from django.contrib import admin
from .models import *
from django.utils.html import format_html
from django.contrib.contenttypes.models import ContentType
from .signatory_layer.models import ERPSignatoryEngine, ERPSignatoryLayer, ERPSignatoryApproval

# Register your models here.
@admin.register(EmailAccounts)
class EmailAccountsAdmin(admin.ModelAdmin):
    list_display = ('name', 'email_address', 'purpose','smtp_server','smtp_port','is_active')
    list_filter = ('purpose','is_active','smtp_server','smtp_port','is_active')
    search_fields = ('name', 'email_address', 'smtp_server','purpose')

@admin.register(EmailTemplate)
class EmailTemplateAdmin(admin.ModelAdmin):
    list_display = ('name', 'subject', 'purpose')
    list_filter = ('purpose',)
    search_fields = ('name', 'subject', 'body_text','body_html','purpose')

class ERPSignatoryLayerInline(admin.TabularInline):
    model = ERPSignatoryLayer
    extra = 0
    fields = ['layer_number', 'name', 'get_signatories_count', 'created_at']
    readonly_fields = ['get_signatories_count', 'created_at']
    ordering = ['layer_number']
    show_change_link = True

    def get_signatories_count(self, obj):
        if obj.pk:
            return obj.signatories.count()
        return 0
    get_signatories_count.short_description = 'Signatories'

@admin.register(ERPSignatoryEngine)
class ERPSignatoryEngineAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'name', 'company', 'location', 'get_task_model', 
        'allow_time_limit', 'time_limit', 'allow_roles_to_override', 'allow_project_manager_override',
        'is_active', 'allow_project_manager_first_signatory','allow_project_signatory',
        'get_layers_count', 'created_at'
    ]
    list_filter = [
        'is_active', 
        'allow_project_manager_first_signatory', 
        'company', 
        'task_content_type',
        'created_at'
    ]
    search_fields = [
        'name', 
        'description', 
        'company__company_name', 
        'location__location_name'
    ]
    readonly_fields = ['created_at', 'updated_at']
    autocomplete_fields = ['company', 'location']
    inlines = [ERPSignatoryLayerInline]
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('name', 'description', 'is_active'),
            'description': (
                'Configure the basic identity of this signatory engine. '
                'The <b>name</b> helps identify this engine in lists. '
                'Use <b>description</b> for internal notes. '
                'Toggle <b>is_active</b> to enable or disable this engine without deleting it.'
            )
        }),
        ('Company & Location', {
            'fields': ('company', 'location'),
            'description': (
                'Define the organizational scope for this signatory engine. '
                '<b>Company</b> is required and determines which company this engine belongs to. '
                '<b>Location</b> is optional — leave blank to apply company-wide, '
                'or select a specific location to restrict this engine to that branch only.'
            )
        }),
        ('Signatory Options', {
            'fields': ('allow_project_manager_first_signatory','allow_project_signatory','allow_line_manager_first_signatory','allow_department_head_first_signatory'),
            'description': 'Configure role-based approval options'
        }),
        ('Task Configuration', {
            'fields': ('task_content_type','task_type'),
            'description': (
                'Select the <b>Task Model</b> (content type) that this signatory engine will handle. '
                'This determines which type of tasks/documents will use this approval workflow. '
                'Each combination of Company + Location + Task Model must be unique.'
            )
        }),
        ('Time Limit Settings', {
            'fields': ('allow_time_limit', 'time_limit'),
            'classes': ('collapse',),
            'description': (
                'Configure time-based restrictions for approval decisions. '
                'Enable <b>Allow Time Limit</b> to enforce a deadline for signatories to change their decision. '
                '<b>Time Limit</b> specifies the duration (e.g., "1 00:00:00" for 1 day, "0 02:00:00" for 2 hours), "0 00:00:45" for 45s '
                'after which a signatory can no longer modify their approval/rejection.'
            )
        }),
        ('Role Override Settings', {
            'fields': ('allow_roles_to_override', 'allow_project_manager_override'),
            'description': (
                '<b>Allow Roles to Override:</b> When enabled, higher-level roles can override '
                'pending statuses of lower levels.<br><br>'
                '<b>Allow Project Manager Override:</b> When enabled, the Project Manager can override '
                'any signatory decision, even if they are not the first signatory.<br><br>'
            )
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',),
            'description': 'System-generated timestamps. These fields are read-only.'
        }),
    )

    def get_task_model(self, obj):
        return obj.task_content_type.model if obj.task_content_type else '-'
    get_task_model.short_description = 'Task Model'
    get_task_model.admin_order_field = 'task_content_type__model'

    def get_layers_count(self, obj):
        count = obj.layers.count()
        return format_html('<b>{}</b>', count)
    get_layers_count.short_description = 'Layers'


@admin.register(ERPSignatoryLayer)
class ERPSignatoryLayerAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'engine', 'layer_number', 'name', 'can_override',
        'get_signatories_count', 'get_signatories_list', 'created_at'
    ]
    list_filter = [
        'engine__company',
        'engine__task_content_type',
        'engine',
        'created_at'
    ]
    search_fields = [
        'name', 
        'engine__name', 
        'engine__company__company_name',
        'signatories__employee_full_name'
    ]
    readonly_fields = ['created_at', 'updated_at', 'get_signatories_display']
    autocomplete_fields = ['engine']
    filter_horizontal = ['signatories']
    ordering = ['engine', 'layer_number']
    
    fieldsets = (
        ('Layer Information', {
            'fields': ('engine', 'layer_number', 'name')
        }),
        ('Signatories', {
            'fields': ('signatories', 'get_signatories_display','can_override')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )

    def get_signatories_count(self, obj):
        return obj.signatories.count()
    get_signatories_count.short_description = 'Count'

    def get_signatories_list(self, obj):
        signatories = obj.signatories.all()[:3]
        names = [s.employee_full_name for s in signatories]
        total = obj.signatories.count()
        if total > 3:
            names.append(f'... +{total - 3} more')
        return ', '.join(names) if names else '-'
    get_signatories_list.short_description = 'Signatories'

    def get_signatories_display(self, obj):
        if not obj.pk:
            return '-'
        signatories = obj.signatories.all()
        if not signatories:
            return 'No signatories assigned'
        items = [f"• {s.employee_id} - {s.employee_full_name}" for s in signatories]
        return format_html('<br>'.join(items))
    get_signatories_display.short_description = 'Current Signatories'


@admin.register(ERPSignatoryApproval)
class ERPSignatoryApprovalAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'get_task_display', 'sequence', 'get_layer_display',
        'role_type', 'status_badge', 'action_by', 'action_at', 'created_at'
    ]
    list_filter = [
        'status',
        'role_type',
        'task_content_type',
        'action_at',
        'created_at'
    ]
    search_fields = [
        'task_object_id',
        'comments',
        'action_by__employee_full_name',
        'action_by__employee_id',
        'layer__name'
    ]
    readonly_fields = [
        'task_content_type', 'task_object_id', 'layer', 'role_type',
        'sequence', 'status', 'action_by','action_by_employee_id',
        'action_by_name','action_at', 'comments',
        'meta_data_display', 'role_approvers_display',
        'approver_employee_id','approver_name','approver_company',
        'created_at', 'updated_at'
    ]
    ordering = ['task_content_type', 'task_object_id', 'sequence']
    
    fieldsets = (
        ('Task Reference', {
            'fields': ('task_content_type', 'task_object_id')
        }),
        ('Approval Configuration', {
            'fields': ('layer', 'role_type', 'sequence', 'role_approvers_display')
        }),
        ('Status', {
            'fields': ('status', 'action_by', 'action_at', 'comments')
        }),
        ('Meta Data', {
            'fields': ('meta_data_display',),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
        ('Extra Information', {
            'fields': ('approver_employee_id','approver_name','approver_company','action_by_employee_id','action_by_name'),
            'classes': ('collapse',)
        }),
    )

    def get_task_display(self, obj):
        return f"{obj.task_content_type.model}:{obj.task_object_id}"
    get_task_display.short_description = 'Task'
    get_task_display.admin_order_field = 'task_object_id'

    def get_layer_display(self, obj):
        if obj.layer:
            return f"Layer {obj.layer.layer_number}: {obj.layer.name}"
        return f"Role: {obj.role_type}"
    get_layer_display.short_description = 'Layer/Role'

    def status_badge(self, obj):
        colors = {
            'Pending': '#f0ad4e',
            'Approved': '#5cb85c',
            'Rejected': '#d9534f',
        }
        color = colors.get(obj.status, '#999')
        return format_html(
            '<span style="background-color: {}; color: white; padding: 3px 8px; '
            'border-radius: 3px; font-size: 11px;">{}</span>',
            color, obj.status
        )
    status_badge.short_description = 'Status'
    status_badge.admin_order_field = 'status'

    def role_approvers_display(self, obj):
        if not obj.pk:
            return '-'
        approvers = obj.role_approvers.all()
        if not approvers:
            return 'No approvers assigned'
        items = [f"• {a.employee_id} - {a.employee_full_name}" for a in approvers]
        return format_html('<br>'.join(items))
    role_approvers_display.short_description = 'Role Approvers'

    def meta_data_display(self, obj):
        if not obj.meta_data:
            return '-'
        import json
        formatted = json.dumps(obj.meta_data, indent=2, default=str)
        return format_html('<pre style="margin: 0;">{}</pre>', formatted)
    meta_data_display.short_description = 'Meta Data'

    def has_add_permission(self, request):
        return False 

    def has_change_permission(self, request, obj=None):
        return False  

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser  


@admin.register(ContentType)
class ContentTypeAdmin(admin.ModelAdmin):
    list_display = ['id', 'app_label', 'model', 'get_full_name']
    list_filter = ['app_label']
    search_fields = ['app_label', 'model']
    ordering = ['app_label', 'model']
    
    def get_full_name(self, obj):
        return f"{obj.app_label}.{obj.model}"
    get_full_name.short_description = 'Full Name'
