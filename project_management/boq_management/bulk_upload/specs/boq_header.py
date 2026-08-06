"""
Bulk upload spec: BOQ Header.

`BOQHeader` is `unique_together (project, project_work)` — one header per work,
full stop. The DB would raise `IntegrityError` on a second one; `validate_row`
catches it first and names the header that already exists, since "this work
already has BOQ header BOQH-2601-0003" is something a row error can say and a
500 cannot.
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

from project_management.bulk_upload.specs import _lookups

from ...models import BOQHeader
from ...serializers.boq_header_serializer import (
    BOQHeaderCreateSerializer,
    BOQHeaderDetailSerializer,
)


class BOQHeaderBulkUploadSpec(BulkUploadSpec):
    key = 'boq-header'
    feature = 'boq-management'
    label = 'BOQ Header'
    description = 'Create BOQ headers under a project work.'

    instructions = (
        'One row per BOQ header. The Code is generated automatically.',
        'Each project work may only have one BOQ header.',
        'Pick the Project first — it filters the Project Work list.',
    )

    needs_sequence_lock = True

    columns = (
        ColumnSpec('project_code', 'Project Code', KIND_LOOKUP, required=True,
                   reference='projects'),
        ColumnSpec('project_work_id', 'Project Work', KIND_LOOKUP, required=True,
                   reference='project_works', depends_on='project_code',
                   help_text='Only works of the chosen project are offered.'),
        ColumnSpec('title', 'Title', KIND_TEXT, required=True, width=32),
    )

    references = (
        ReferenceSpec('projects', 'Ref - Projects', _lookups.load_projects),
        ReferenceSpec(
            'project_works', 'Ref - Project Works', _lookups.load_project_works,
            parent_field='project_code',
        ),
    )

    unique_within_file = (('project_work_id',),)

    def sample_row(self, ctx):
        projects = _lookups.load_projects(ctx)
        works = _lookups.load_project_works(ctx)
        return {
            'project_code': projects[0]['code'] if projects else 'PRJ-001',
            'project_work_id': works[0]['code'] if works else '',
            'title': 'Foundation BOQ',
        }

    def _resolve(self, ctx, row, errors):
        project = _lookups.resolve(
            _lookups.project_map(ctx), row.get('project_code'),
            'Project Code', errors, 'project_code', required=True,
        )
        project_work = _lookups.resolve(
            _lookups.project_work_map(ctx), row.get('project_work_id'),
            'Project Work', errors, 'project_work_id', required=True,
        )
        if project_work is not None and project is not None and project_work.project_id != project.pk:
            errors.add(
                f'Project Work "{project_work.project_work_id}" belongs to a '
                f'different project. Pick a work under the chosen project.',
                'project_work_id',
            )
        if project_work is not None and not errors and BOQHeader.objects.filter(
            project_work=project_work,
        ).exists():
            existing = BOQHeader.objects.filter(project_work=project_work).first()
            errors.add(
                f'Project Work "{project_work.project_work_id}" already has a '
                f'BOQ header ({existing.code}). Each work may only have one.',
                'project_work_id',
            )
        payload = {
            'project': project.pk if project else None,
            'project_work': project_work.pk if project_work else None,
            'title': row.get('title'),
        }
        return payload

    def validate_row(self, ctx, row, errors):
        payload = self._resolve(ctx, row, errors)
        if errors:
            return row
        serializer = BOQHeaderCreateSerializer(data=payload)
        if not serializer.is_valid():
            errors.extend_from_serializer(serializer.errors)
        return row

    def commit_row(self, ctx, normalized):
        errors = RowErrors()
        payload = self._resolve(ctx, normalized, errors)
        if errors:
            raise ValueError(errors[0]['message'])

        serializer = BOQHeaderCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()

        from bulk_operations.utils.audit import log_bulk_action

        log_bulk_action(
            ctx.job, 'CREATE', instance,
            changes={'created': BOQHeaderDetailSerializer(instance).data},
            operation='BOQ header created via bulk upload',
        )
        return instance, f'{instance.code} — {instance.title}'


boq_header_bulk_spec = register_spec(BOQHeaderBulkUploadSpec())
