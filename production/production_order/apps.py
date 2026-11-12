from django.apps import AppConfig


class ProductionOrderConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'production.production_order'
    label = 'production_order'
    verbose_name = 'Production Orders'

    def ready(self):
        from system_manager.signatory_layer.handler_registry import register_approval_handler
        from production.production_order.models import ProductionOrder
        register_approval_handler(
            ProductionOrder, 'production.production_order.utils.production_order_service.OrderApprovalHandler',
            'production-management/production-orders/{id}', 'Production')
