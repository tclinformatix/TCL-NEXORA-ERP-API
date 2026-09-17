from django.db import migrations, models


class Migration(migrations.Migration):
    """
    PurchaseOrder.value_added_tax_percentage / advance_income_tax_percentage were only ever
    defaults that pre-fill new line items, but their names read as the rate applied to the
    whole PO. Rename them to default_* in code.

    State-only: ``db_column`` keeps the physical column names, so this migration issues no
    SQL — no table lock, and code built before or after it can run against the same schema
    during a deploy.
    """

    dependencies = [
        ('procurement', '0025_purchaseorder_additional_discount_amount_and_more'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.RenameField(
                    model_name='purchaseorder',
                    old_name='value_added_tax_percentage',
                    new_name='default_value_added_tax_percentage',
                ),
                migrations.RenameField(
                    model_name='purchaseorder',
                    old_name='advance_income_tax_percentage',
                    new_name='default_advance_income_tax_percentage',
                ),
                migrations.AlterField(
                    model_name='purchaseorder',
                    name='default_value_added_tax_percentage',
                    field=models.DecimalField(
                        db_column='value_added_tax_percentage', decimal_places=3, default=0,
                        help_text='Default VAT % pre-filled on new line items (e.g. 15.000). Not applied to totals.',
                        max_digits=18,
                    ),
                ),
                migrations.AlterField(
                    model_name='purchaseorder',
                    name='default_advance_income_tax_percentage',
                    field=models.DecimalField(
                        db_column='advance_income_tax_percentage', decimal_places=3, default=0,
                        help_text='Default AIT % pre-filled on new line items (e.g. 5.000). Not applied to totals.',
                        max_digits=18,
                    ),
                ),
            ],
        ),
    ]
