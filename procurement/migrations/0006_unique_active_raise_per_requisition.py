from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('procurement', '0005_alter_purchasepayablelineitem_item'),
    ]

    operations = [
        migrations.AddConstraint(
            model_name='requisitionraisedforpo',
            constraint=models.UniqueConstraint(
                condition=~models.Q(status='CANCELLED'),
                fields=['requisition_no'],
                name='unique_active_raise_per_requisition',
            ),
        ),
    ]
