from django.apps import AppConfig


class SalesOrderConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'sales.sales_order'
    verbose_name = 'Sales Orders'

    def ready(self):
        from customer_management.utils.credit_service import register_exposure_provider
        from customer_management.utils.customer_overview import register_customer_section
        from system_manager.signatory_layer.handler_registry import register_approval_handler
        from sales.sales_order.models import SalesOrder
        from sales.sales_order.utils.sales_order_service import customer_orders, open_order_value
        register_approval_handler(
            SalesOrder, 'sales.sales_order.utils.sales_order_service.SalesOrderApprovalHandler',
            'sales-management/sales-orders/{id}', 'Sales')
        register_exposure_provider('open_orders', 'Open sales orders (not yet invoiced)', open_order_value)
        register_customer_section('sales_orders', 'Sales orders', customer_orders)
