from django.apps import AppConfig


class BomConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'production.bom'
    label = 'bom'
    verbose_name = 'Bill of Materials'

    def ready(self):
        from system_manager.signatory_layer.handler_registry import register_approval_handler
        from production.bom.models import BillOfMaterial
        register_approval_handler(
            BillOfMaterial, 'production.bom.utils.bom_service.BOMApprovalHandler',
            'production-management/bom/{id}', 'Production')
