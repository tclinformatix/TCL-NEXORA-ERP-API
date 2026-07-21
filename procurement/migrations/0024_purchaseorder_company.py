import django.db.models.deletion
from django.db import migrations, models


def assign_default_company(apps, schema_editor):
    PurchaseOrder = apps.get_model('procurement', 'PurchaseOrder')
    CompanyModelSnapShot = apps.get_model('snapshot', 'CompanyModelSnapShot')

    orphaned_pos = PurchaseOrder.objects.filter(company__isnull=True)
    if not orphaned_pos.exists():
        return

    company = CompanyModelSnapShot.objects.get(reference_id='1', reference_source='hrm')
    orphaned_pos.update(company=company)


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('snapshot', '0005_alter_companymodelsnapshot_reference_id_and_more'),
        ('procurement', '0023_alter_procurementaccountingconfig_default_ap_account_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='purchaseorder',
            name='company',
            field=models.ForeignKey(
                null=True, blank=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='purchase_orders',
                to='snapshot.companymodelsnapshot',
            ),
        ),
        migrations.RunPython(assign_default_company, noop_reverse),
        migrations.AlterField(
            model_name='purchaseorder',
            name='company',
            field=models.ForeignKey(
                null=False, blank=False,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='purchase_orders',
                to='snapshot.companymodelsnapshot',
            ),
        ),
    ]
