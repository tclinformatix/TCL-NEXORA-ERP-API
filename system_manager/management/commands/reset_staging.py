"""
Empty the staging database: drop every table, then migrate from nothing.

    python manage.py reset_staging --yes

Runs from HRM's deploy/staging/reset.sh, which reseeds afterwards. Refuses to run on
anything but staging.
"""
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from system_manager.management.staging import require_staging


class Command(BaseCommand):
    help = 'Drop every table in the staging database and migrate from nothing.'
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument('--yes', action='store_true', help='Required: this deletes everything.')

    def handle(self, *args, yes=False, **options):
        require_staging()
        if not yes:
            raise CommandError('This deletes everything in the staging database. Add --yes.')
        with connection.cursor() as cursor:
            # One at a time: all at once needs thousands of locks, from a pool that
            # every database on the server shares, production's included.
            for table in connection.introspection.table_names(cursor):
                cursor.execute(f'DROP TABLE IF EXISTS {connection.ops.quote_name(table)} CASCADE')
            cursor.execute('DROP SCHEMA public CASCADE')
            cursor.execute('CREATE SCHEMA public')
        connection.close()
        call_command('migrate', interactive=False, verbosity=0)
        cache.clear()  # staging's own Redis index: settings/staging.py checks it
        self.stdout.write(self.style.SUCCESS('Staging database emptied and migrated.'))
