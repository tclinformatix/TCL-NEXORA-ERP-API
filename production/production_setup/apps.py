from django.apps import AppConfig


class ProductionSetupConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'production.production_setup'
    verbose_name = 'Production Setup'
