from django.apps import AppConfig


class IntercompanyConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'accounting.intercompany'
    label = 'intercompany'
    verbose_name = 'Inter-company'
