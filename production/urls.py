"""Mounted at /api/production/ — one router per production sub-app."""
from django.urls import include, path

from production.production_setup.urls import router as setup_router

app_name = 'production'

urlpatterns = [
    path('', include(setup_router.urls)),
]
