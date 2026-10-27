from django.apps import AppConfig


class CustomerManagementConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'customer_management'
    verbose_name = 'Customer Management'

    def ready(self):
        from customer_management.utils import credit_service  # noqa: F401  registers the ledger exposure
        from customer_management.utils import customer_overview  # noqa: F401  registers the base sections
