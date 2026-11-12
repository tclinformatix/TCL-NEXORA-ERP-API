from django.apps import AppConfig


class ProductionCostingConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'production.costing'
    label = 'production_costing'
    verbose_name = 'Production Costing'
