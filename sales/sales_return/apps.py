from django.apps import AppConfig


class SalesReturnConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'sales.sales_return'
    verbose_name = 'Sales Returns & Notes'

    def ready(self):
        from customer_management.utils.customer_overview import register_customer_section
        from system_manager.signatory_layer.handler_registry import register_approval_handler
        from sales.sales_return.models import CreditNote, DebitNote
        from sales.sales_return.utils.note_service import customer_notes
        from sales.sales_return.utils.return_service import customer_returns
        register_approval_handler(
            CreditNote, 'sales.sales_return.utils.note_service.CreditNoteApprovalHandler',
            'sales-management/credit-notes/{id}', 'Sales')
        register_approval_handler(
            DebitNote, 'sales.sales_return.utils.note_service.DebitNoteApprovalHandler',
            'sales-management/debit-notes/{id}', 'Sales')
        register_customer_section('returns', 'Returns', customer_returns)
        register_customer_section('notes', 'Credit & debit notes', customer_notes)
