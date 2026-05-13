# Generated manually on 2026-05-13

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('requisition_management', '0004_rename_total_consumed_quantity_on_requisition_date_requisitionlineitem_total_approved_quantity_on_re'),
    ]

    operations = [
        migrations.RenameField(
            model_name='requisitionlineitem',
            old_name='total_approved_quantity_on_requisition_date',
            new_name='total_committed_quantity_on_requisition_date',
        ),
    ]
