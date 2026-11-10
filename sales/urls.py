"""Mounted at /api/sales/ — one router per sales sub-app."""
from django.urls import include, path

from sales.delivery.urls import router as delivery_router
from sales.pricing.urls import router as pricing_router
from sales.receivables.urls import router as receivables_router
from sales.revenue.urls import router as revenue_router
from sales.sales_invoice.urls import router as invoice_router
from sales.quotation.urls import router as quotation_router
from sales.sales_order.urls import router as sales_order_router
from sales.sales_return.urls import router as return_router
from sales.sales_setup.urls import router as setup_router

app_name = 'sales'

urlpatterns = [
    path('', include(setup_router.urls)),
    path('', include(pricing_router.urls)),
    path('', include(quotation_router.urls)),
    path('', include(sales_order_router.urls)),
    path('', include(delivery_router.urls)),
    path('', include(invoice_router.urls)),
    path('', include(receivables_router.urls)),
    path('', include(return_router.urls)),
    path('', include(revenue_router.urls)),
    path('reports/', include('sales.reports.urls')),
]
