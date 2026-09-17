import django.db.models.deletion
from decimal import Decimal

from django.db import migrations, models

ZERO = Decimal('0')


def forwards(apps, schema_editor):
    """
    Move each PO's single "others" charge and its additional discount into adjustment rows.

    Grand totals do not change: grand = lines total + others − additional discount before,
    and lines total + Σ added − Σ deducted after. The header's discount_amount used to hold
    line discounts + additional discount; the additional part is now a row, so it is taken
    out of discount_amount to keep the stored header consistent without a recalculation.
    """
    PurchaseOrder = apps.get_model('procurement', 'PurchaseOrder')
    Adjustment = apps.get_model('procurement', 'PurchaseOrderAdjustment')

    rows = []
    to_update = []
    queryset = PurchaseOrder.objects.filter(
        models.Q(additional_discount_amount__gt=0)
        | models.Q(additional_discount_amount__lt=0)
        | models.Q(others_additional_particulars_amount__gt=0)
        | models.Q(others_additional_particulars_amount__lt=0)
    ).only(
        'id', 'discount_amount', 'additional_discount_amount',
        'others_additional_particulars', 'others_additional_particulars_amount',
    )
    for po in queryset.iterator(chunk_size=500):
        sequence = 1
        others = po.others_additional_particulars_amount or ZERO
        if others:
            rows.append(Adjustment(
                purchase_order_id=po.id,
                sequence=sequence,
                name=(po.others_additional_particulars or '').strip() or 'Other charges',
                # Defensive: a negative "other charge" was a deduction all along.
                direction='ADD' if others > ZERO else 'DEDUCT',
                amount=abs(others),
            ))
            sequence += 1
        additional = po.additional_discount_amount or ZERO
        if additional:
            rows.append(Adjustment(
                purchase_order_id=po.id,
                sequence=sequence,
                name='Additional discount',
                direction='DEDUCT' if additional > ZERO else 'ADD',
                amount=abs(additional),
            ))
            po.discount_amount = (po.discount_amount or ZERO) - additional
            to_update.append(po)

    Adjustment.objects.bulk_create(rows, batch_size=500)
    PurchaseOrder.objects.bulk_update(to_update, ['discount_amount'], batch_size=500)


def backwards(apps, schema_editor):
    """Fold adjustment rows back into the single fields (names of multiple additions are joined)."""
    PurchaseOrder = apps.get_model('procurement', 'PurchaseOrder')
    Adjustment = apps.get_model('procurement', 'PurchaseOrderAdjustment')

    by_po = {}
    for adj in Adjustment.objects.order_by('purchase_order_id', 'sequence', 'id').iterator(chunk_size=500):
        entry = by_po.setdefault(adj.purchase_order_id, {'add': ZERO, 'names': [], 'deduct': ZERO})
        if adj.direction == 'ADD':
            entry['add'] += adj.amount
            entry['names'].append(adj.name)
        else:
            entry['deduct'] += adj.amount

    for po in PurchaseOrder.objects.filter(pk__in=list(by_po)).iterator(chunk_size=500):
        entry = by_po[po.pk]
        po.others_additional_particulars = '; '.join(entry['names'])[:200] or None
        po.others_additional_particulars_amount = entry['add']
        po.additional_discount_amount = entry['deduct']
        po.discount_amount = (po.discount_amount or ZERO) + entry['deduct']
        po.save(update_fields=[
            'others_additional_particulars', 'others_additional_particulars_amount',
            'additional_discount_amount', 'discount_amount',
        ])


class Migration(migrations.Migration):
    """
    Replace the single "others" charge and the separate additional discount with any number
    of named PO-level adjustments, each added to or deducted from the grand total.

    The three old columns are removed from Django's state only. They stay in the table with a
    database DEFAULT 0 — new inserts no longer name them, and code built before this migration
    that is still running during a deploy never reads a NULL amount. A follow-up migration
    can drop them.
    """

    dependencies = [
        ('procurement', '0026_purchaseorder_rename_header_tax_rates_to_default'),
        ('snapshot', '0006_employeemodelsnapshot_salary_location_id'),
    ]

    operations = [
        migrations.CreateModel(
            name='PurchaseOrderAdjustment',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('sequence', models.PositiveIntegerField(default=1, help_text='Display order within the PO (auto-managed)')),
                ('name', models.CharField(max_length=200)),
                ('direction', models.CharField(choices=[('ADD', 'Add'), ('DEDUCT', 'Deduct')], help_text='ADD increases the grand total; DEDUCT reduces it.', max_length=10)),
                ('amount', models.DecimalField(decimal_places=3, help_text='Always positive — the direction carries the sign.', max_digits=18)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('created_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='created_po_adjustments', to='snapshot.employeemodelsnapshot')),
                ('purchase_order', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='adjustments', to='procurement.purchaseorder')),
            ],
            options={
                'verbose_name': 'Purchase Order Adjustment',
                'verbose_name_plural': 'Purchase Order Adjustments',
                'ordering': ['purchase_order', 'sequence', 'id'],
                'constraints': [models.CheckConstraint(condition=models.Q(('amount__gt', 0)), name='po_adjustment_amount_positive')],
            },
        ),
        migrations.RunPython(forwards, backwards),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.RemoveField(model_name='purchaseorder', name='additional_discount_amount'),
                migrations.RemoveField(model_name='purchaseorder', name='others_additional_particulars'),
                migrations.RemoveField(model_name='purchaseorder', name='others_additional_particulars_amount'),
            ],
            database_operations=[
                migrations.RunSQL(
                    sql=(
                        'ALTER TABLE "procurement_purchaseorder" '
                        'ALTER COLUMN "additional_discount_amount" SET DEFAULT 0, '
                        'ALTER COLUMN "others_additional_particulars_amount" SET DEFAULT 0;'
                    ),
                    reverse_sql=(
                        'ALTER TABLE "procurement_purchaseorder" '
                        'ALTER COLUMN "additional_discount_amount" DROP DEFAULT, '
                        'ALTER COLUMN "others_additional_particulars_amount" DROP DEFAULT;'
                    ),
                ),
            ],
        ),
        migrations.AlterField(
            model_name='purchaseorder',
            name='discount_amount',
            field=models.DecimalField(decimal_places=3, default=0, help_text='Sum of line item discounts. PO-level deductions are PurchaseOrderAdjustment rows.', max_digits=18),
        ),
        migrations.AlterField(
            model_name='purchaseorder',
            name='grand_total',
            field=models.DecimalField(decimal_places=3, default=0, help_text='Lines total (gross + VAT − AIT − line discounts) + added adjustments − deducted adjustments', max_digits=18),
        ),
    ]
