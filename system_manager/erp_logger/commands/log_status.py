from django.core.management.base import BaseCommand
from pathlib import Path
from django.conf import settings
import os

class Command(BaseCommand):
    help = 'Quick log status check'
    
    def handle(self, *args, **options):
        logs_dir = Path(settings.BASE_DIR) / 'logs'
        
        if not logs_dir.exists():
            self.stdout.write(self.style.ERROR('❌ Logs directory does not exist'))
            return
        
        self.stdout.write(self.style.SUCCESS('✅ ERP Logger Status'))
        self.stdout.write(f"📁 Logs directory: {logs_dir}")
        
        # Check log files
        log_files = ['requests.log', 'errors.log', 'auth.log', 'general.log']
        
        for log_file in log_files:
            file_path = logs_dir / log_file
            if file_path.exists():
                size = file_path.stat().st_size
                size_mb = size / 1024 / 1024
                self.stdout.write(f"✅ {log_file}: {size_mb:.2f} MB")
            else:
                self.stdout.write(f"⚪ {log_file}: Not created yet")
        
        # Check permissions
        try:
            test_file = logs_dir / '.test'
            test_file.write_text('test')
            test_file.unlink()
            self.stdout.write("✅ Write permissions: OK")
        except Exception as e:
            self.stdout.write(f"❌ Write permissions: {e}")
        
        self.stdout.write("")
        self.stdout.write("💡 Use 'python manage.py log_maintenance --info' for detailed info")