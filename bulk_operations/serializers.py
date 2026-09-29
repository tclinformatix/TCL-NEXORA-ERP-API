"""
Read serializers for the bulk job API.

`BulkUploadJobStatusSerializer` is deliberately small — it is polled every second
or two while a job runs, so it carries only what the progress UI draws and never
touches the row table.
"""
from rest_framework import serializers

from .models import BulkUploadJob, BulkUploadJobRow


class BulkUploadJobRowSerializer(serializers.ModelSerializer):
    errors_list = serializers.SerializerMethodField()
    error_text = serializers.CharField(read_only=True)

    class Meta:
        model = BulkUploadJobRow
        fields = [
            'id', 'row_number', 'section', 'document_key', 'is_valid', 'errors_list',
            'error_text', 'warnings', 'commit_state', 'commit_error',
            'created_object_id', 'created_object_label', 'raw', 'normalized',
        ]

    def get_errors_list(self, obj):
        return obj.errors or []


class BulkUploadJobStatusSerializer(serializers.ModelSerializer):
    """The polling payload. Keep it cheap."""

    status_display = serializers.CharField(source='get_status_display', read_only=True)
    is_active = serializers.BooleanField(read_only=True)
    is_terminal = serializers.BooleanField(read_only=True)
    is_awaiting_confirmation = serializers.BooleanField(read_only=True)
    is_stale = serializers.BooleanField(read_only=True)

    class Meta:
        model = BulkUploadJob
        fields = [
            'id', 'status', 'status_display', 'status_message', 'progress_percent',
            'total_rows', 'valid_rows', 'invalid_rows', 'committed_rows',
            'skipped_rows', 'failed_rows', 'total_documents', 'committed_documents',
            'strict_mode', 'executor', 'is_active', 'is_terminal',
            'is_awaiting_confirmation', 'is_stale',
            'created_at', 'validated_at', 'committed_at', 'finished_at',
        ]


class BulkUploadJobListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    format_display = serializers.CharField(source='get_upload_format_display', read_only=True)
    kind_display = serializers.CharField(source='get_kind_display', read_only=True)
    created_by_name = serializers.SerializerMethodField()
    spec_label = serializers.SerializerMethodField()
    has_error_report = serializers.SerializerMethodField()

    class Meta:
        model = BulkUploadJob
        fields = [
            'id', 'feature', 'spec_key', 'spec_label', 'kind', 'kind_display',
            'upload_format', 'format_display', 'original_filename',
            'status', 'status_display', 'status_message', 'progress_percent',
            'total_rows', 'valid_rows', 'invalid_rows', 'committed_rows',
            'skipped_rows', 'failed_rows', 'total_documents', 'committed_documents',
            'strict_mode', 'executor', 'created_by_name', 'has_error_report',
            'retry_of',
            'created_at', 'validated_at', 'committed_at', 'finished_at',
        ]

    def get_created_by_name(self, obj):
        employee = obj.created_by
        if not employee:
            return None
        return f'{employee.employee_full_name} ({employee.employee_id})'

    def get_spec_label(self, obj):
        from .registry import has_spec, get_spec

        return get_spec(obj.spec_key).label if has_spec(obj.spec_key) else obj.spec_key

    def get_has_error_report(self, obj):
        return bool(obj.invalid_rows or obj.failed_rows)


class BulkUploadJobDetailSerializer(BulkUploadJobListSerializer):
    class Meta(BulkUploadJobListSerializer.Meta):
        fields = BulkUploadJobListSerializer.Meta.fields + [
            'company', 'params', 'result_summary', 'heartbeat_at', 'celery_task_id',
        ]


def build_spec_payload(spec, format_permissions):
    """
    What the format chooser needs: the spec plus which formats this user may use.

    `format_permissions` is `{format: {'allowed', 'action', 'reason'}}` from
    `permissions.allowed_formats` — a disabled option with a reason beats a
    silently missing one, and naming the missing action makes it a support answer
    rather than a mystery.
    """
    def _column_payload(column):
        return {
            'key': column.key,
            'header': column.header,
            'kind': column.kind,
            'required': column.required,
            'help_text': column.help_text,
            'reference': column.reference,
            'depends_on': column.depends_on,
            'locked': column.locked,
            'choices': [str(c) for c in column.choices],
        }

    return {
        'key': spec.key,
        'feature': spec.feature,
        'label': spec.label,
        'description': spec.description,
        'is_document_shaped': spec.is_document_shaped,
        'is_sectioned': spec.is_sectioned,
        'document_key_column': spec.document_key_column,
        'instructions': list(spec.instructions),
        'prepopulates': bool(spec.prepopulates),
        'formats': [
            {
                'value': upload_format,
                'allowed': bool(state.get('allowed')),
                'action': state.get('action', ''),
                'reason': state.get('reason', ''),
            }
            for upload_format, state in (format_permissions or {}).items()
        ],
        'columns': [
            _column_payload(column) for column in spec.columns if column.is_input
        ],
        # Populated only for a sectioned ("master") spec — one entry per sheet,
        # in upload order. `columns` above stays empty for such a spec.
        'sections': [
            {
                'key': section.key,
                'title': section.title,
                'document_key_column': section.document_key_column,
                'instructions': list(section.instructions),
                'columns': [
                    _column_payload(column)
                    for column in section.columns
                    if column.is_input
                ],
            }
            for section in spec.sections
        ],
    }
