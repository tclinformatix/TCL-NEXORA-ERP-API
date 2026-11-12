from django.apps import AppConfig


class ProductionCostingConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'production.costing'
    label = 'production_costing'
    verbose_name = 'Production Costing'

    def ready(self):
        from system_manager.signatory_layer.handler_registry import register_approval_handler
        from production.costing.models import OverheadTrueUpRun
        register_approval_handler(
            OverheadTrueUpRun, 'production.costing.utils.overhead_true_up_service.TrueUpApprovalHandler',
            'production-management/overhead-true-up/{id}', 'Production')
