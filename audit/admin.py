from django.contrib import admin
from django.utils.html import format_html
from .models import CRUDLog


@admin.register(CRUDLog)
class CRUDLogAdmin(admin.ModelAdmin):
    """
    Simple read-only admin interface for viewing audit logs
    """
    
    # Display these fields in the list view
    list_display = [
        'timestamp',
        'action_badge',
        'object_display_name',
        'user_display_name',
        'user_type_badge',
        'get_change_summary',
    ]
    
    # Add filters in the right sidebar
    list_filter = [
        'action',
        'user_type',
        'timestamp',
        'content_type',
    ]
    
    # Add search functionality
    search_fields = [
        'object_display_name',
        'user_display_name',
        'operation',
        'object_id',
    ]
    
    # Default ordering (newest first)
    ordering = ['-timestamp']
    
    # Fields to show when viewing a single log
    readonly_fields = [
        'id',
        'timestamp',
        'action',
        'user_type',
        'user_display_name',
        'user_content_type',
        'user_id',
        'content_type',
        'object_id',
        'object_display_name',
        'operation',
        'changes',
        'ip_address',
        'user_agent',
        'additional_context',
    ]
    
    # Organize fields in the detail view
    fieldsets = (
        ('Action Information', {
            'fields': ('timestamp', 'action', 'operation')
        }),
        ('User Information', {
            'fields': ('user_type', 'user_display_name', 'user_id', 'user_content_type')
        }),
        ('Object Information', {
            'fields': ('content_type', 'object_id', 'object_display_name')
        }),
        ('Changes', {
            'fields': ('changes', 'additional_context'),
            'classes': ('collapse',)  # Collapsed by default
        }),
        ('Metadata', {
            'fields': ('ip_address', 'user_agent', 'id'),
            'classes': ('collapse',)  # Collapsed by default
        }),
    )
    
    # Make all logs read-only (can't edit or delete audit logs)
    def has_add_permission(self, request):
        return False
    
    def has_change_permission(self, request, obj=None):
        return False
    
    def has_delete_permission(self, request, obj=None):
        return False
    
    # Custom display methods
    def action_badge(self, obj):
        """Display action with color badge"""
        colors = {
            'CREATE': '#28a745',  # Green
            'UPDATE': '#ffc107',  # Yellow
            'DELETE': '#dc3545',  # Red
            'APPROVE': '#17a2b8',  # Blue
            'REJECT': '#6c757d',  # Gray
            'ARCHIVE': '#6f42c1',  # Purple
            'GENERATE': '#20c997',  # Teal
            'DOWNLOAD': '#fd7e14',  # Orange
        }
        color = colors.get(obj.action, '#6c757d')
        return format_html(
            '<span style="background-color: {}; color: white; padding: 3px 10px; border-radius: 3px; font-weight: bold;">{}</span>',
            color,
            obj.get_action_display()
        )
    action_badge.short_description = 'Action'
    
    def user_type_badge(self, obj):
        """Display user type with badge"""
        if obj.user_type == 'HRM_EMPLOYEE':
            color = '#007bff'
            text = 'HRM'
        else:
            color = '#6c757d'
            text = 'Django'
        
        return format_html(
            '<span style="background-color: {}; color: white; padding: 2px 8px; border-radius: 3px; font-size: 11px;">{}</span>',
            color,
            text
        )
    user_type_badge.short_description = 'User Type'
    
    # Show 50 items per page instead of default 100
    list_per_page = 50

from django.contrib import admin
from snapshot.models import (
    CompanyModelSnapShot,
    LocationModelSnapshot,
    EmployeeModelSnapshot,
)
from audit.models import SyncAuditLog


@admin.register(SyncAuditLog)
class SyncAuditLogAdmin(admin.ModelAdmin):
    list_display = [
        'sync_type',
        'entity_type',
        'sync_status',
        'records_processed',
        'records_created',
        'records_updated',
        'records_failed',
        'triggered_by',
        'started_at',
        'duration_seconds'
    ]
    list_filter = [
        'sync_type',
        'entity_type',
        'sync_status',
        'triggered_by',
        'started_at'
    ]
    search_fields = ['error_message']
    readonly_fields = [
        'id',
        'sync_type',
        'entity_type',
        'sync_status',
        'records_processed',
        'records_created',
        'records_updated',
        'records_failed',
        'error_message',
        'error_details',
        'started_at',
        'completed_at',
        'duration_seconds',
        'triggered_by'
    ]
    ordering = ['-started_at']
    
    def has_add_permission(self, request):
        return False
    
    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(CompanyModelSnapShot)
class CompanySnapshotAdmin(admin.ModelAdmin):
    list_display = [
        'company_name',
        'reference_id',
        'company_type',
        'company_status',
        'health',
        'last_synced_at'
    ]
    list_filter = ['health', 'company_type', 'company_status', 'reference_source']
    search_fields = ['company_name', 'company_legal_name', 'reference_id']
    readonly_fields = [
        'id',
        'reference_id',
        'reference_source',
        'last_synced_at',
        'created_at'
    ]
    ordering = ['-last_synced_at']


@admin.register(LocationModelSnapshot)
class LocationSnapshotAdmin(admin.ModelAdmin):
    list_display = [
        'location_name',
        'location_code',
        'location_type',
        'company_name',
        'city',
        'health',
        'last_synced_at'
    ]
    list_filter = ['health', 'location_type', 'reference_source']
    search_fields = [
        'location_name',
        'location_code',
        'company_name',
        'reference_id',
        'city'
    ]
    readonly_fields = [
        'id',
        'reference_id',
        'reference_source',
        'last_synced_at',
        'created_at'
    ]
    ordering = ['-last_synced_at']


@admin.register(EmployeeModelSnapshot)
class EmployeeSnapshotAdmin(admin.ModelAdmin):
    list_display = [
        'employee_id',
        'employee_full_name',
        'employee_status',
        'company_name',
        'health',
        'last_synced_at'
    ]
    list_filter = ['health', 'employee_status']
    search_fields = [
        'employee_id',
        'employee_full_name',
        'employee_first_name',
        'employee_last_name',
        'company_name'
    ]
    readonly_fields = [
        'employee_id',
        'last_updated_at',
        'last_synced_at',
        'created_at'
    ]
    ordering = ['-last_synced_at']