from django.apps import AppConfig


class PricingConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'sales.pricing'
    verbose_name = 'Sales Pricing'

    def ready(self):
        from system_manager.signatory_layer.handler_registry import register_approval_handler
        from sales.pricing.models import PriceList
        register_approval_handler(
            PriceList, 'sales.pricing.utils.price_list_service.PriceListApprovalHandler',
            'sales-management/price-lists/{id}', 'Sales')
