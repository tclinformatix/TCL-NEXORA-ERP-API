from django.contrib import admin

from .models import HRMTaskType, HRMTaskSnapshot


@admin.register(HRMTaskType)
class HRMTaskTypeAdmin(admin.ModelAdmin):
    list_display = ['key', 'label', 'is_active', 'updated_at']
    search_fields = ['key', 'label']


@admin.register(HRMTaskSnapshot)
class HRMTaskSnapshotAdmin(admin.ModelAdmin):
    list_display = ['task_type', 'hrm_object_id', 'company', 'status', 'last_synced_at']
    list_filter = ['task_type', 'status']
    search_fields = ['hrm_object_id']
