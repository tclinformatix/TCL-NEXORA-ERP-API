from django.core.management.base import BaseCommand
from ..utils import *

class Command(BaseCommand):
    help = 'ERP Log maintenance and information'
    
    def add_arguments(self, parser):
        parser.add_argument(
            '--info',
            action='store_true',
            help='Show log files information'
        )
        parser.add_argument(
            '--compress',
            action='store_true',
            help='Compress old log files'
        )
        parser.add_argument(
            '--cleanup',
            action='store_true',
            help='Clean up old compressed files'
        )
        parser.add_argument(
            '--errors',
            action='store_true',
            help='Show recent errors'
        )
        parser.add_argument(
            '--all',
            action='store_true',
            help='Run all maintenance tasks'
        )
    
    def handle(self, *args, **options):
        if options['info'] or options['all']:
            self.show_log_info()
        
        if options['compress'] or options['all']:
            self.compress_logs()
        
        if options['cleanup'] or options['all']:
            self.cleanup_logs()
        
        if options['errors']:
            self.show_recent_errors()
        
        if not any(options.values()):
            self.stdout.write(self.style.WARNING(
                'No action specified. Use --help to see available options.'
            ))
    
    def show_log_info(self):
        """Show information about log files"""
        self.stdout.write(self.style.SUCCESS('=== LOG FILES INFO ==='))
        
        log_files = get_log_files_info()
        if not log_files:
            self.stdout.write('No log files found')
            return
        
        for log_file in log_files:
            self.stdout.write(f"📄 {log_file['name']}")
            self.stdout.write(f"   Size: {log_file['size']}")
            self.stdout.write(f"   Modified: {log_file['modified']}")
            self.stdout.write("")
    
    def compress_logs(self):
        """Compress old log files"""
        self.stdout.write(self.style.SUCCESS('=== COMPRESSING OLD LOGS ==='))
        
        compressed = compress_old_logs()
        if compressed > 0:
            self.stdout.write(f"✅ Compressed {compressed} old log files")
        else:
            self.stdout.write("No old log files to compress")
    
    def cleanup_logs(self):
        """Clean up old compressed files"""
        self.stdout.write(self.style.SUCCESS('=== CLEANING UP OLD LOGS ==='))
        
        removed = clean_old_compressed_logs()
        if removed > 0:
            self.stdout.write(f"🗑️  Removed {removed} old compressed files")
        else:
            self.stdout.write("No old compressed files to remove")
    
    def show_recent_errors(self):
        """Show recent errors"""
        self.stdout.write(self.style.SUCCESS('=== RECENT ERRORS (Last 24h) ==='))
        
        errors = get_recent_errors(hours=24, max_lines=50)
        if not errors:
            self.stdout.write("✅ No recent errors found")
            return
        
        self.stdout.write(f"Found {len(errors)} recent error entries:")
        self.stdout.write("")
        
        for error in errors[-10:]:  # Show last 10 errors
            self.stdout.write(f"❌ {error}")