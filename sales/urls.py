"""Mounted at /api/sales/ — one router per sales sub-app."""
from django.urls import include, path

from sales.sales_setup.urls import router as setup_router

app_name = 'sales'

urlpatterns = [
    path('', include(setup_router.urls)),
]
