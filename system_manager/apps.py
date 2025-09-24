import os
from django.apps import AppConfig
from pathlib import Path

class SystemManagerConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'system_manager'
    verbose_name = "System Manager"
    
    def ready(self):
        """Initialize logger when Django starts"""
        # Create logs directory if it doesn't exist
        from django.conf import settings
        logs_dir = Path(settings.BASE_DIR) / 'logs'
        logs_dir.mkdir(exist_ok=True)
        
        # Set proper permissions
        try:
            os.chmod(logs_dir, 0o755)
        except (OSError, PermissionError):
            pass  # Ignore permission errors in some environments
