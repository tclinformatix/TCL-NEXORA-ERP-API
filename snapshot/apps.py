from django.apps import AppConfig


class SnapshotConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'snapshot'

    def ready(self):
        import snapshot.webhook_handlers