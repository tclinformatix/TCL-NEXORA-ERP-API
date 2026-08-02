from django.contrib import admin

from .models import BulkUploadJob, BulkUploadJobRow


class BulkUploadJobRowInline(admin.TabularInline):
    model = BulkUploadJobRow
    extra = 0
    max_num = 0
    can_delete = False
    fields = ('row_number', 'document_key', 'is_valid', 'commit_state',
              'created_object_label', 'error_text')
    readonly_fields = fields
    ordering = ('row_number',)

    def error_text(self, obj):
        return obj.error_text or '—'
    error_text.short_description = 'Errors'


@admin.register(BulkUploadJob)
class BulkUploadJobAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'spec_key', 'kind', 'upload_format', 'status',
                    'executor', 'total_rows', 'valid_rows', 'invalid_rows',
                    'committed_rows', 'company')
    list_filter = ('status', 'kind', 'upload_format', 'executor', 'feature')
    search_fields = ('id', 'spec_key', 'original_filename', 'created_by__employee_id')
    readonly_fields = ('id', 'created_at', 'validated_at', 'committed_at',
                       'finished_at', 'heartbeat_at', 'celery_task_id',
                       'result_summary', 'params')
    inlines = [BulkUploadJobRowInline]
    date_hierarchy = 'created_at'
