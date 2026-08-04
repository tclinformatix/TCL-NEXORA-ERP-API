"""
Bulk upload spec: Work Type.

Delegates every rule to `WorkTypeCreateSerializer` — the same serializer the
single-record "Create Work Type" screen uses — so a row that would be rejected
there is rejected here too, and nothing about validation lives twice.
"""
from bulk_operations.registry import register_spec
from bulk_operations.spec import (
    KIND_LOOKUP,
    KIND_TEXT,
    BulkUploadSpec,
    ColumnSpec,
    ReferenceSpec,
    RowErrors,
)

from ...serializers.work_type_serializers import WorkTypeCreateSerializer, WorkTypeDetailSerializer
from . import _lookups


class WorkTypeBulkUploadSpec(BulkUploadSpec):
    key = 'work-type'
    feature = 'work-type'
    label = 'Work Type'
    description = 'Create work types under a project.'

    instructions = (
        'One row per work type. Pick the Project first.',
    )

    needs_sequence_lock = False

    columns = (
        ColumnSpec('project_code', 'Project Code', KIND_LOOKUP, required=True,
                   reference='projects',
                   help_text='The project this work type belongs to.'),
        ColumnSpec('work_type', 'Work Type', KIND_TEXT, required=True, width=32),
    )

    references = (
        ReferenceSpec('projects', 'Ref - Projects', _lookups.load_projects),
    )

    unique_within_file = (('project_code', 'work_type'),)

    def sample_row(self, ctx):
        projects = _lookups.load_projects(ctx)
        return {
            'project_code': projects[0]['code'] if projects else 'PRJ-001',
            'work_type': 'Civil Works',
        }

    def _resolve(self, ctx, row, errors):
        project = _lookups.resolve(
            _lookups.project_map(ctx), row.get('project_code'),
            'Project Code', errors, 'project_code', required=True,
        )
        payload = {
            'company': str(ctx.company_id),
            'project': project.pk if project else None,
            'work_type': row.get('work_type'),
        }
        return payload

    def validate_row(self, ctx, row, errors):
        payload = self._resolve(ctx, row, errors)
        if errors:
            return row
        serializer = WorkTypeCreateSerializer(data=payload)
        if not serializer.is_valid():
            errors.extend_from_serializer(serializer.errors)
        return row

    def commit_row(self, ctx, normalized):
        errors = RowErrors()
        payload = self._resolve(ctx, normalized, errors)
        if errors:
            raise ValueError(errors[0]['message'])

        serializer = WorkTypeCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()

        from bulk_operations.utils.audit import log_bulk_action

        log_bulk_action(
            ctx.job, 'CREATE', instance,
            changes={'created': WorkTypeDetailSerializer(instance).data},
            operation='Work type created via bulk upload',
        )
        return instance, instance.work_type


work_type_bulk_spec = register_spec(WorkTypeBulkUploadSpec())
