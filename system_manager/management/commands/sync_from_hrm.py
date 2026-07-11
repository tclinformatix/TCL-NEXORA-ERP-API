from django.core.management.base import BaseCommand
from sync_consumer.services import SyncService
from sync_consumer.utils import HRMServiceClient

class Command(BaseCommand):
    help = 'Manually sync data from HRM system'

    ENTITY_METHODS = {
        'companies': 'sync_companies',
        'locations': 'sync_locations',
        'employees': 'sync_employees',
        'skills': 'sync_skills',
        'pay_rates': 'sync_pay_rates',
        'leave': 'sync_leave',
        'attendance': 'sync_attendance',
        'shifts': 'sync_shifts',
    }

    def add_arguments(self, parser):
        parser.add_argument(
            '--entity',
            type=str,
            choices=['all'] + list(self.ENTITY_METHODS.keys()),
            default='all',
            help='Entity type to sync (default: all)'
        )

        parser.add_argument(
            '--check-health',
            action='store_true',
            help='Check HRM service health before syncing'
        )

        parser.add_argument(
            '--full',
            action='store_true',
            help='Force a full re-sync, ignoring the incremental high-water mark'
        )

    def handle(self, *args, **options):
        entity = options['entity']
        check_health = options['check_health']
        full = options['full']

        # Check HRM health if requested
        if check_health:
            self.stdout.write("Checking HRM service health...")
            client = HRMServiceClient()
            if not client.check_health():
                self.stdout.write(
                    self.style.ERROR('❌ HRM service is not responding')
                )
                return
            self.stdout.write(
                self.style.SUCCESS('✅ HRM service is healthy')
            )
        
        sync_service = SyncService()

        try:
            if entity == 'all':
                self.stdout.write(
                    f"Starting {'full' if full else 'incremental'} sync (all entities)...")
                results = sync_service.sync_all(triggered_by='management_command', full=full)

                self.stdout.write(self.style.SUCCESS('\n📊 Sync Results:'))
                for key in self.ENTITY_METHODS:
                    self._display_stats(key.title(), results.get(key))

                if not results.get('overall_success', True):
                    failures = results.get('failures', {})
                    self.stdout.write(self.style.ERROR(
                        f'\n❌ Some entities failed: {failures}'))
                    return
            else:
                method_name = self.ENTITY_METHODS[entity]
                self.stdout.write(f"Syncing {entity}...")
                stats = getattr(sync_service, method_name)(
                    triggered_by='management_command', full=full)
                self._display_stats(entity.title(), stats)

            self.stdout.write(
                self.style.SUCCESS('\n✅ Sync completed successfully!')
            )

        except Exception as e:
            self.stdout.write(
                self.style.ERROR(f'\n❌ Sync failed: {str(e)}')
            )
    
    def _display_stats(self, entity_name, stats):
        """Helper to display sync statistics"""
        if not stats:
            return
        
        self.stdout.write(f'\n{entity_name}:')
        self.stdout.write(f'  Processed: {stats.get("processed", 0)}')
        self.stdout.write(
            self.style.SUCCESS(f'  Created: {stats.get("created", 0)}')
        )
        self.stdout.write(
            self.style.SUCCESS(f'  Updated: {stats.get("updated", 0)}')
        )
        
        failed = stats.get('failed', 0)
        if failed > 0:
            self.stdout.write(
                self.style.ERROR(f'  Failed: {failed}')
            )
        else:
            self.stdout.write(f'  Failed: {failed}')