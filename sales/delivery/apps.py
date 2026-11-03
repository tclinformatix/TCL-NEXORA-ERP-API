from django.apps import AppConfig


class DeliveryConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'sales.delivery'
    verbose_name = 'Deliveries'

    def ready(self):
        from customer_management.utils.credit_service import register_exposure_provider
        from customer_management.utils.customer_overview import register_customer_section
        from sales.delivery.utils.delivery_service import customer_deliveries, delivered_not_invoiced_value
        register_exposure_provider('delivered_not_invoiced', 'Delivered, not yet invoiced',
                                   delivered_not_invoiced_value)
        register_customer_section('deliveries', 'Deliveries', customer_deliveries)
