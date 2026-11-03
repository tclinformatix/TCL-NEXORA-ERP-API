from rest_framework.routers import DefaultRouter

from sales.sales_invoice.views import SalesInvoiceViewSet

router = DefaultRouter()
router.register(r'invoices', SalesInvoiceViewSet, basename='sales-invoices')
