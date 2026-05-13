"""
Enable the PostgreSQL pg_trgm extension required for trigram-based fuzzy
search on requisition_no and description fields.

Requires:
  - PostgreSQL backend (not SQLite / MySQL)
  - 'django.contrib.postgres' in INSTALLED_APPS
  - Database user must have CREATE EXTENSION privilege (or the extension
    must already be installed at the cluster level by a superuser).
"""
from django.contrib.postgres.operations import TrigramExtension
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('requisition_management', '0001_initial'),
    ]

    operations = [
        TrigramExtension(),
    ]
