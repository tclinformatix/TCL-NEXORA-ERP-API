from django.db import migrations, models
from django.utils import timezone


def populate_raise_no(apps, schema_editor):
    RequisitionRaisedForPO = apps.get_model('procurement', 'RequisitionRaisedForPO')
    date_str = timezone.now().strftime('%y%m%d')
    counters = {}
    for record in RequisitionRaisedForPO.objects.select_related('requisition_no').order_by('created_at'):
        req_no = record.requisition_no.requisition_no
        project_prefix = req_no.split('-REQ-')[0] if '-REQ-' in req_no else req_no
        base = f'{project_prefix}-RAISE-{date_str}'
        counters[base] = counters.get(base, 0) + 1
        record.raise_no = f'{base}-{counters[base]}'
        record.save(update_fields=['raise_no'])


class Migration(migrations.Migration):

    dependencies = [
        ('procurement', '0018_alter_requisitionraisedforpo_status'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='requisitionraisedforpo',
            name='unique_active_raise_per_requisition',
        ),
        migrations.AddField(
            model_name='requisitionraisedforpo',
            name='raise_no',
            field=models.CharField(blank=True, max_length=60, null=True),
        ),
        migrations.RunPython(populate_raise_no, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='requisitionraisedforpo',
            name='raise_no',
            field=models.CharField(max_length=60, unique=True),
        ),
    ]
