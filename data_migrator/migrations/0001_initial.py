from django.db import migrations


class Migration(migrations.Migration):
    """
    Creates the unmanaged BankMigrationProxy model.
    managed=False means Django will NOT create a database table;
    this migration is purely bookkeeping for the admin registration.
    """

    initial = True
    dependencies = []

    operations = [
        migrations.CreateModel(
            name='BankMigrationProxy',
            fields=[],
            options={
                'verbose_name': 'KGeCom Bank Migration',
                'verbose_name_plural': 'KGeCom Bank Migrations',
                'app_label': 'data_migrator',
                'managed': False,
            },
        ),
    ]
