from django.apps import AppConfig


class QuotationConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'sales.quotation'
    verbose_name = 'Sales Quotations'

    def ready(self):
        from customer_management.utils.customer_overview import register_customer_section
        from system_manager.signatory_layer.handler_registry import register_approval_handler
        from sales.quotation.models import Quotation
        from sales.quotation.utils.quotation_service import customer_quotations
        register_approval_handler(
            Quotation, 'sales.quotation.utils.quotation_service.QuotationApprovalHandler',
            'sales-management/quotations/{id}', 'Sales')
        register_customer_section('quotations', 'Quotations', customer_quotations)
