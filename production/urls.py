"""Mounted at /api/production/ — one router per production sub-app."""
from django.urls import include, path

from production.bom.urls import router as bom_router
from production.costing.urls import router as costing_router
from production.execution.urls import router as execution_router
from production.mrp.urls import router as mrp_router
from production.production_order.urls import router as order_router
from production.production_setup.urls import router as setup_router

app_name = 'production'

urlpatterns = [
    path('reports/', include('production.reports.urls')),
    path('', include(setup_router.urls)),
    path('', include(bom_router.urls)),
    path('', include(order_router.urls)),
    path('', include(execution_router.urls)),
    path('', include(costing_router.urls)),
    path('', include(mrp_router.urls)),
]
