from django.contrib.postgres.operations import AddIndexConcurrently
from django.db import migrations, models


class Migration(migrations.Migration):
    # CREATE INDEX CONCURRENTLY cannot run inside a transaction, and a plain
    # CREATE INDEX would block voucher writes for the whole build.
    atomic = False

    dependencies = [
        ('accounting', '0027_journalentry_je_company_status_date_idx_and_more'),
    ]

    operations = [
        AddIndexConcurrently(
            model_name='journalentry',
            index=models.Index(fields=['company', '-created_at'], name='je_company_created_at_idx'),
        ),
    ]
