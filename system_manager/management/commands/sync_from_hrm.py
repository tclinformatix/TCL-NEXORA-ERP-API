from django.core.management.base import BaseCommand
from sync_consumer.services import SyncService
from sync_consumer.utils import HRMServiceClient

class Command(BaseCommand):
    help = 'Manually sync data from HRM system'

    def add_arguments(self, parser):
        parser.add_argument(
            '--entity',
            type=str,
            choices=['all', 'companies', 'locations', 'employees'],
            default='all',
            help='Entity type to sync (default: all)'
        )
        
        parser.add_argument(
            '--check-health',
            action='store_true',
            help='Check HRM service health before syncing'
        )

    def handle(self, *args, **options):
        entity = options['entity']
        check_health = options['check_health']
        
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
                self.stdout.write("Starting full sync...")
                results = sync_service.sync_all(triggered_by='management_command')
                
                self.stdout.write(self.style.SUCCESS('\n📊 Sync Results:'))
                self._display_stats('Companies', results.get('companies'))
                self._display_stats('Locations', results.get('locations'))
                self._display_stats('Employees', results.get('employees'))
            
            elif entity == 'companies':
                self.stdout.write("Syncing companies...")
                stats = sync_service.sync_companies(triggered_by='management_command')
                self._display_stats('Companies', stats)
            
            elif entity == 'locations':
                self.stdout.write("Syncing locations...")
                stats = sync_service.sync_locations(triggered_by='management_command')
                self._display_stats('Locations', stats)
            
            elif entity == 'employees':
                self.stdout.write("Syncing employees...")
                stats = sync_service.sync_employees(triggered_by='management_command')
                self._display_stats('Employees', stats)
            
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