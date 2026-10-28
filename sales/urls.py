"""Mounted at /api/sales/ — one router per sales sub-app."""
from django.urls import include, path

from sales.pricing.urls import router as pricing_router
from sales.quotation.urls import router as quotation_router
from sales.sales_order.urls import router as sales_order_router
from sales.sales_setup.urls import router as setup_router

app_name = 'sales'

urlpatterns = [
    path('', include(setup_router.urls)),
    path('', include(pricing_router.urls)),
    path('', include(quotation_router.urls)),
    path('', include(sales_order_router.urls)),
]
