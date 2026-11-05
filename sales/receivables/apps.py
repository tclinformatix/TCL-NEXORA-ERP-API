from django.apps import AppConfig


class ReceivablesConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'sales.receivables'
    verbose_name = 'Receivables'

    def ready(self):
        from customer_management.utils.customer_overview import register_customer_section
        from sales.receivables.utils.settlement_service import customer_open_items
        register_customer_section('open_items', 'Open items', customer_open_items)
        from sales.receivables.utils.ar_open_items import customer_ageing
        register_customer_section('ageing', 'Ageing', customer_ageing)

        from accounting.receipt_management.utils.allocation_targets import register_open_amount
        from project_management.planning_and_forecasting.models.construction_billing import InterimPaymentCertificate
        from sales.receivables.utils.settlement_service import document_open_for_receipt, ipc_open_for_receipt
        from sales.sales_invoice.models import SalesInvoice
        from sales.sales_return.models import DebitNote
        register_open_amount(SalesInvoice, document_open_for_receipt)
        register_open_amount(DebitNote, document_open_for_receipt)
        register_open_amount(InterimPaymentCertificate, ipc_open_for_receipt)
