from django.db import migrations, models


def use_monthly_reset(apps, schema_editor):
    apps.get_model('accounting', 'JournalSequence').objects.filter(reset='YEAR').update(reset='MONTH')


def restore_yearly_reset(apps, schema_editor):
    apps.get_model('accounting', 'JournalSequence').objects.filter(reset='MONTH').update(reset='YEAR')


class Migration(migrations.Migration):
    dependencies = [
        ('accounting', '0028_journalentry_je_company_created_at_idx'),
    ]

    operations = [
        migrations.RunPython(use_monthly_reset, restore_yearly_reset),
        migrations.AlterField(
            model_name='journalsequence',
            name='reset',
            field=models.CharField(
                choices=[('MONTH', 'Monthly'), ('NEVER', 'Never')],
                default='MONTH',
                max_length=10,
            ),
        ),
        migrations.AlterField(
            model_name='journalsequence',
            name='last_reset_year',
            field=models.PositiveIntegerField(default=0, verbose_name='Last reset month (YYMM)'),
        ),
    ]
