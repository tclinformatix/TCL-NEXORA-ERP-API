from django.apps import AppConfig


class ProductionExecutionConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'production.execution'
    label = 'production_execution'
    verbose_name = 'Production Execution'

    def ready(self):
        from system_manager.signatory_layer.handler_registry import register_approval_handler
        from production.execution.models import ProductionReceipt
        register_approval_handler(
            ProductionReceipt, 'production.execution.utils.receipt_service.ReceiptApprovalHandler',
            'production-management/production-execution/receipts/{id}', 'Production')
