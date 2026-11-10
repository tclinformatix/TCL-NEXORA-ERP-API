"""Mounted at /api/production/ — one router per production sub-app."""
from django.urls import include, path

from production.bom.urls import router as bom_router
from production.production_setup.urls import router as setup_router

app_name = 'production'

urlpatterns = [
    path('', include(setup_router.urls)),
    path('', include(bom_router.urls)),
]
