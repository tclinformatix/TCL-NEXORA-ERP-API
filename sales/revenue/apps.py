from django.apps import AppConfig


class RevenueConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'sales.revenue'
    verbose_name = 'Revenue'

    def ready(self):
        from customer_management.utils.customer_overview import register_customer_section
        from sales.revenue.utils.deferred_service import customer_schedules
        register_customer_section('deferred_revenue', 'Deferred revenue', customer_schedules)
