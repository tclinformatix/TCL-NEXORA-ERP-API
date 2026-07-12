# Requisition line-item type redesign: collapse the five nature-based types into
# a binary that encodes ONLY budget linkage.
#   RAW_MATERIAL / SERVICE / CONSUMABLE / EQUIPMENT → BUDGETED_BOQ_ITEMS
#   OVERHEAD                                        → GENERAL_ITEMS
#
# Historical project_work / boq_budgeting_line values are intentionally left
# untouched (kept for reporting history); the null-invariant on GENERAL_ITEMS is
# enforced only for new/DRAFT lines in RequisitionLineItem.clean().

from django.db import migrations, models


# Forward: legacy nature-type → budget-linkage type
FORWARD_MAP = {
    'RAW_MATERIAL': 'BUDGETED_BOQ_ITEMS',
    'SERVICE': 'BUDGETED_BOQ_ITEMS',
    'CONSUMABLE': 'BUDGETED_BOQ_ITEMS',
    'EQUIPMENT': 'BUDGETED_BOQ_ITEMS',
    'OVERHEAD': 'GENERAL_ITEMS',
}

# Reverse is inherently lossy (2 → 5). Map back to representative legacy types so
# the migration is reversible for local rollbacks; original raw/service/consumable/
# equipment distinctions cannot be recovered.
REVERSE_MAP = {
    'BUDGETED_BOQ_ITEMS': 'RAW_MATERIAL',
    'GENERAL_ITEMS': 'OVERHEAD',
}


def _remap(apps, mapping):
    RequisitionLineItem = apps.get_model('requisition_management', 'RequisitionLineItem')
    for old_value, new_value in mapping.items():
        RequisitionLineItem.objects.filter(
            requisition_item_type=old_value
        ).update(requisition_item_type=new_value)


def forwards(apps, schema_editor):
    _remap(apps, FORWARD_MAP)


def backwards(apps, schema_editor):
    _remap(apps, REVERSE_MAP)


class Migration(migrations.Migration):

    dependencies = [
        ('requisition_management', '0014_alter_requisitionlineitem_issued_quantity'),
    ]

    operations = [
        # Choices are not enforced at the DB level, so the remap can run either
        # side of the AlterField. Alter first so the field metadata is consistent.
        migrations.AlterField(
            model_name='requisitionlineitem',
            name='requisition_item_type',
            field=models.CharField(
                choices=[
                    ('BUDGETED_BOQ_ITEMS', 'Budgeted BOQ Items'),
                    ('GENERAL_ITEMS', 'General Items'),
                ],
                default='GENERAL_ITEMS',
                max_length=20,
            ),
        ),
        migrations.RunPython(forwards, backwards),
    ]
