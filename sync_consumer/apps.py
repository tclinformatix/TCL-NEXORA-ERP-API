from django.apps import AppConfig


class SyncConsumerConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'sync_consumer'

    def ready(self):
        import sync_consumer.tasks