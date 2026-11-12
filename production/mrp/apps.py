from django.apps import AppConfig


class ProductionMrpConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'production.mrp'
    label = 'production_mrp'
    verbose_name = 'Production MRP'
