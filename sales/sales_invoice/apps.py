from django.apps import AppConfig


class SalesInvoiceConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'sales.sales_invoice'
    verbose_name = 'Sales Invoices'

    def ready(self):
        from customer_management.utils.credit_service import register_exposure_provider
        from customer_management.utils.customer_overview import register_customer_section
        from system_manager.signatory_layer.handler_registry import register_approval_handler
        from sales.sales_invoice.models import SalesInvoice
        from sales.sales_invoice.utils.invoice_service import customer_invoices, unposted_direct_value
        register_approval_handler(
            SalesInvoice, 'sales.sales_invoice.utils.invoice_service.SalesInvoiceApprovalHandler',
            'sales-management/sales-invoices/{id}', 'Sales')
        register_exposure_provider('unposted_invoices', 'Direct invoices awaiting approval', unposted_direct_value)
        register_customer_section('invoices', 'Invoices', customer_invoices)
