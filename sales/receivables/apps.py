from django.apps import AppConfig


class ReceivablesConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'sales.receivables'
    verbose_name = 'Receivables'

    def ready(self):
        from customer_management.utils.customer_overview import register_customer_section
        from sales.receivables.utils.settlement_service import customer_open_items
        register_customer_section('open_items', 'Open items', customer_open_items)
