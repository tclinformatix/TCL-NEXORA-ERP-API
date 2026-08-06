from django.db import migrations, models


def _check_no_duplicates(apps, schema_editor):
    """
    Refuse to loosen the constraint if it would silently start allowing
    something that already looks wrong.

    The old constraints (`WorkType.work_type` and `WorkBreakdown.name` both
    globally `unique=True`) are *stricter* than the scoped ones this migration
    installs, so in the ordinary case there is nothing to find here — a
    duplicate scoped tuple would have already been a duplicate global value,
    which the old constraint would have refused at INSERT time. This exists as
    a safety net for rows that reached the database some other way (a data
    migration, a raw SQL insert, a restored backup) and must not be papered
    over by a migration that only ever loosens things.
    """
    WorkType = apps.get_model('project_management', 'WorkType')
    WorkBreakdown = apps.get_model('project_management', 'WorkBreakdown')

    duplicate_work_types = list(
        WorkType.objects.values('company_id', 'project_id', 'work_type')
        .annotate(dupes=models.Count('id'))
        .filter(dupes__gt=1)
    )
    if duplicate_work_types:
        raise RuntimeError(
            'Cannot apply scoped uniqueness to WorkType: found rows sharing '
            f'(company, project, work_type): {duplicate_work_types[:10]}. '
            'Resolve these duplicates before re-running this migration.'
        )

    duplicate_breakdowns = list(
        WorkBreakdown.objects.values('work_type_id', 'name')
        .annotate(dupes=models.Count('id'))
        .filter(dupes__gt=1)
    )
    if duplicate_breakdowns:
        raise RuntimeError(
            'Cannot apply scoped uniqueness to WorkBreakdown: found rows '
            f'sharing (work_type, name): {duplicate_breakdowns[:10]}. Resolve '
            'these duplicates before re-running this migration.'
        )


class Migration(migrations.Migration):

    dependencies = [
        ('project_management', '0016_workbreakdown_parent'),
    ]

    operations = [
        migrations.RunPython(_check_no_duplicates, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='worktype',
            name='work_type',
            field=models.CharField(blank=False, null=False),
        ),
        migrations.AlterField(
            model_name='workbreakdown',
            name='name',
            field=models.CharField(blank=False, max_length=100, null=False),
        ),
        migrations.AlterUniqueTogether(
            name='worktype',
            unique_together={('company', 'project', 'work_type')},
        ),
        migrations.AlterUniqueTogether(
            name='workbreakdown',
            unique_together={('work_type', 'name')},
        ),
    ]
