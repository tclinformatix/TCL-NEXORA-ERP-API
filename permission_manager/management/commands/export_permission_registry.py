"""
Push this service's permission requirements to HRM.

HRM owns the Feature/Action/Permission tables. Until now the only way a feature
came into existence was by being a key in the HRM frontend's menu file, so every
ERP feature name was an orphan and its decorators denied unconditionally.

    python manage.py export_permission_registry            # dry run
    python manage.py export_permission_registry --apply
"""
import json

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from permission_manager.client import HRMPermissionClient
from permission_manager.registry import (
    PERMISSION_REGISTRY,
    iter_pairs,
    load_all_permission_modules,
    snapshot,
)


class Command(BaseCommand):
    help = "Send this service's (feature, action) requirements to HRM so they become grantable."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='Actually push. Without this the command only prints the snapshot.')
        parser.add_argument('--service', default=None,
                            help='Override the service name (defaults to settings.SERVICE_NAME).')
        parser.add_argument('--json', action='store_true', help='Print the raw payload.')

    def handle(self, *args, **options):
        load_all_permission_modules()

        service = options['service'] or getattr(settings, 'SERVICE_NAME', 'erp')
        payload = snapshot(service)
        pairs = list(iter_pairs())

        if options['json']:
            self.stdout.write(json.dumps(payload, indent=2))
        else:
            self.stdout.write(self.style.MIGRATE_HEADING(f"Permission registry for '{service}'"))
            self.stdout.write(f"  features : {len(PERMISSION_REGISTRY)}")
            self.stdout.write(f"  pairs    : {len(pairs)}")
            for feature in sorted(payload['features'])[:40]:
                actions = ', '.join(payload['features'][feature]['actions'])
                self.stdout.write(f"    - {feature}: {actions}")
            if len(payload['features']) > 40:
                self.stdout.write(f"    ... and {len(payload['features']) - 40} more")

        if not options['apply']:
            self.stdout.write(self.style.NOTICE("Dry run — nothing sent. Re-run with --apply."))
            return

        response = HRMPermissionClient._make_hrm_request('feature/sync-registry/', payload)
        if response is None:
            raise CommandError(
                "HRM did not accept the registry. Check HRM_API_BASE_URL, SERVICE_AUTH_SECRET "
                "and that this service is listed in HRM's ALLOWED_SERVICES."
            )

        self.stdout.write(self.style.SUCCESS(
            f"Synced: {response.get('features_created', 0)} feature(s), "
            f"{response.get('actions_created', 0)} action(s), "
            f"{response.get('permissions_created', 0)} permission(s) created in HRM."
        ))
