from django.db import migrations, models

# Requisition statuses whose quantities count as committed against the budget.
COMMITTED_STATUSES = ('SUBMITTED', 'APPROVED')


def forwards(apps, schema_editor):
    """
    Convert existing snapshots from the old formula
        committed = others (self excluded);  remaining = budget - others - own
    to the new status-aware formula
        committed = SUBMITTED+APPROVED incl. self iff self is committed;
        remaining = budget - committed

    Lossless arithmetic transform — it does not re-query current commitments, so
    each snapshot's historical "committed by others" is preserved; only this
    line's own quantity is re-placed according to its requisition status.
    """
    RLI = apps.get_model('requisition_management', 'RequisitionLineItem')
    for line in (RLI.objects.select_related('requisition')
                 .exclude(total_committed_quantity_on_requisition_date__isnull=True)):
        if line.remaining_quantity_on_requisition_date is None:
            continue
        own = line.requisition_quantity or 0
        if line.requisition.requisition_status in COMMITTED_STATUSES:
            # self IS committed -> move own qty into committed; remaining already correct
            line.total_committed_quantity_on_requisition_date += own
            line.save(update_fields=['total_committed_quantity_on_requisition_date'])
        else:
            # DRAFT / REJECTED / other -> self NOT committed -> free own qty back to remaining
            line.remaining_quantity_on_requisition_date += own
            line.save(update_fields=['remaining_quantity_on_requisition_date'])


def backwards(apps, schema_editor):
    RLI = apps.get_model('requisition_management', 'RequisitionLineItem')
    for line in (RLI.objects.select_related('requisition')
                 .exclude(total_committed_quantity_on_requisition_date__isnull=True)):
        if line.remaining_quantity_on_requisition_date is None:
            continue
        own = line.requisition_quantity or 0
        if line.requisition.requisition_status in COMMITTED_STATUSES:
            line.total_committed_quantity_on_requisition_date -= own
            line.save(update_fields=['total_committed_quantity_on_requisition_date'])
        else:
            line.remaining_quantity_on_requisition_date -= own
            line.save(update_fields=['remaining_quantity_on_requisition_date'])


class Migration(migrations.Migration):

    dependencies = [
        ('requisition_management', '0012_requisition_rejected_at_requisition_rejected_by_and_more'),
    ]

    operations = [
        migrations.AlterField(
            model_name='requisitionlineitem',
            name='total_committed_quantity_on_requisition_date',
            field=models.DecimalField(blank=True, decimal_places=3, default=0.0, help_text='Sum of SUBMITTED + APPROVED requisition quantities for the same BOQ item at the last status transition; includes this requisition only while it is itself SUBMITTED/APPROVED (snapshot)', max_digits=18, null=True),
        ),
        migrations.AlterField(
            model_name='requisitionlineitem',
            name='remaining_quantity_on_requisition_date',
            field=models.DecimalField(blank=True, decimal_places=3, default=0.0, help_text='budget_quantity − total_committed (snapshot; refreshed on submit/reject)', max_digits=18, null=True),
        ),
        migrations.RunPython(forwards, backwards),
    ]
