"""Bulk upload spec: Project Type. The simplest spec — a name, nothing else."""
from bulk_operations.registry import register_spec
from bulk_operations.spec import KIND_TEXT, BulkUploadSpec, ColumnSpec, RowErrors

from ...serializers.project_type_serializers import (
    ProjectTypeCreateSerializer,
    ProjectTypeDetailSerializer,
)


class ProjectTypeBulkUploadSpec(BulkUploadSpec):
    key = 'project-type'
    feature = 'project-types'
    label = 'Project Type'
    description = 'Create project types for this company.'

    instructions = ('One row per project type.',)

    columns = (
        ColumnSpec('type_name', 'Type Name', KIND_TEXT, required=True, width=32),
    )

    unique_within_file = (('type_name',),)

    def sample_row(self, ctx):
        return {'type_name': 'Infrastructure'}

    def validate_row(self, ctx, row, errors):
        payload = {'company': str(ctx.company_id), 'type_name': row.get('type_name')}
        serializer = ProjectTypeCreateSerializer(data=payload)
        if not serializer.is_valid():
            errors.extend_from_serializer(serializer.errors)
        return row

    def commit_row(self, ctx, normalized):
        payload = {'company': str(ctx.company_id), 'type_name': normalized.get('type_name')}
        serializer = ProjectTypeCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()

        from bulk_operations.utils.audit import log_bulk_action

        log_bulk_action(
            ctx.job, 'CREATE', instance,
            changes={'created': ProjectTypeDetailSerializer(instance).data},
            operation='Project type created via bulk upload',
        )
        return instance, instance.type_name


project_type_bulk_spec = register_spec(ProjectTypeBulkUploadSpec())
