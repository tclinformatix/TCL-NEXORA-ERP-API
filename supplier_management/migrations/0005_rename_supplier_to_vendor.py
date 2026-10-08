from django.db import migrations


class Migration(migrations.Migration):
    """Rename ``Supplier`` -> ``Vendor`` in place.

    ``AlterModelTable`` pins the physical table to its original name
    (``supplier_management_supplier``) so the subsequent ``RenameModel`` finds
    old and new ``db_table`` identical and therefore skips the physical
    ``ALTER TABLE RENAME`` — no data move. FK columns on downstream tables are
    named from the *field* (``supplier_id``), so they are untouched, and the
    project-state FK/M2M targets are rewritten automatically by the framework.
    A normal (non state-only) ``RenameModel`` injects ``RenameContentType``,
    renaming the existing ``django_content_type`` row in place while preserving
    its PK, so existing ``SubsidiaryEntity`` GenericForeignKeys stay valid.
    """

    # Every migration that still names ``supplier_management.supplier`` must be
    # ordered BEFORE this rename, or the graph may place one of them after it and
    # the project state fails to resolve the lazy reference. Their own
    # dependencies only reach 0004, which leaves the ordering free — these pin it.
    dependencies = [
        ('supplier_management', '0004_alter_supplier_supplier_name'),
        ('asset_management', '0001_initial'),
        ('payment_management', '0001_initial'),
        ('inventory_management', '0007_batch_itemsupplier_serialnumber_uomconversion_and_more'),
        ('procurement', '0008_procurementaccountingconfig_ait_payable_account_and_more'),
        ('planning_and_forecasting', '0053_constructionaccountingconfig_ap_control_account_and_more'),
    ]

    operations = [
        migrations.AlterModelTable(
            name='supplier',
            table='supplier_management_supplier',
        ),
        migrations.RenameModel(
            old_name='Supplier',
            new_name='Vendor',
        ),
        migrations.AlterModelOptions(
            name='vendor',
            options={
                'verbose_name': 'Vendor Information',
                'verbose_name_plural': 'Vendor Informations',
            },
        ),
    ]
