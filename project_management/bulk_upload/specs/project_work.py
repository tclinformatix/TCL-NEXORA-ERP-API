"""
Bulk upload spec: Project Work.

Used from both places project works can be created: the dedicated Project
Works page (no `project_code` param — every row names its own project) and the
project detail page's Works section (`project_code` passed in `params`, which
narrows the Project dropdown to that one project — see `_lookups.load_projects`).
"""
from bulk_operations.registry import register_spec
from bulk_operations.spec import (
    KIND_CHOICE,
    KIND_DATE,
    KIND_LOOKUP,
    KIND_TEXT,
    BulkUploadSpec,
    ColumnSpec,
    ReferenceSpec,
    RowErrors,
)

from ...models import ProjectWorks
from ...serializers.project_work_serializers import (
    ProjectWorksCreateSerializer,
    ProjectWorksDetailSerializer,
)
from . import _lookups


class ProjectWorkBulkUploadSpec(BulkUploadSpec):
    key = 'project-work'
    feature = 'project-works'
    label = 'Project Work'
    description = 'Create works under a project.'

    instructions = (
        'One row per work. The Work ID is generated automatically.',
        'Pick the Project first — it filters the Parent Work list.',
        'Expected Delivery Date cannot be in the past.',
    )

    needs_sequence_lock = True

    columns = (
        ColumnSpec('project_code', 'Project Code', KIND_LOOKUP, required=True,
                   reference='projects'),
        ColumnSpec('project_work_name', 'Work Name', KIND_TEXT, required=True, width=32),
        ColumnSpec('parent_work_id', 'Parent Work', KIND_LOOKUP,
                   reference='project_works', depends_on='project_code',
                   help_text='Only works of the chosen project are offered.'),
        ColumnSpec(
            'project_work_status', 'Status', KIND_CHOICE,
            choices=tuple(value for value, _label in ProjectWorks.PROJECT_WORK_STATUS_CHOICES),
            default='pending', width=16,
        ),
        ColumnSpec('expected_delivery_date', 'Expected Delivery Date', KIND_DATE, width=18),
    )

    references = (
        ReferenceSpec('projects', 'Ref - Projects', _lookups.load_projects),
        ReferenceSpec(
            'project_works', 'Ref - Project Works', _lookups.load_project_works,
            parent_field='project_code',
        ),
    )

    unique_within_file = (('project_code', 'project_work_name'),)

    def sample_row(self, ctx):
        projects = _lookups.load_projects(ctx)
        return {
            'project_code': projects[0]['code'] if projects else 'PRJ-001',
            'project_work_name': 'Foundation',
            'project_work_status': 'pending',
        }

    def _resolve(self, ctx, row, errors):
        project = _lookups.resolve(
            _lookups.project_map(ctx), row.get('project_code'),
            'Project Code', errors, 'project_code', required=True,
        )
        parent_work = _lookups.resolve(
            _lookups.project_work_map(ctx), row.get('parent_work_id'),
            'Parent Work', errors, 'parent_work_id', required=False,
        )
        if parent_work is not None and project is not None and parent_work.project_id != project.pk:
            errors.add(
                f'Parent Work "{parent_work.project_work_id}" belongs to a '
                f'different project. Pick a parent work under the same project.',
                'parent_work_id',
            )
        payload = {
            'project': project.pk if project else None,
            'project_work_name': row.get('project_work_name'),
            'parent_work': parent_work.pk if parent_work else None,
            'project_work_status': row.get('project_work_status') or 'pending',
        }
        if row.get('expected_delivery_date') not in (None, ''):
            payload['expected_delivery_date'] = row.get('expected_delivery_date')
        return payload

    def validate_row(self, ctx, row, errors):
        payload = self._resolve(ctx, row, errors)
        if errors:
            return row
        serializer = ProjectWorksCreateSerializer(data=payload)
        if not serializer.is_valid():
            errors.extend_from_serializer(serializer.errors)
        return row

    def commit_row(self, ctx, normalized):
        errors = RowErrors()
        payload = self._resolve(ctx, normalized, errors)
        if errors:
            raise ValueError(errors[0]['message'])

        serializer = ProjectWorksCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()

        from bulk_operations.utils.audit import log_bulk_action

        log_bulk_action(
            ctx.job, 'CREATE', instance,
            changes={'created': ProjectWorksDetailSerializer(instance).data},
            operation='Project work created via bulk upload',
        )
        return instance, f'{instance.project_work_id} — {instance.project_work_name}'


project_work_bulk_spec = register_spec(ProjectWorkBulkUploadSpec())
