from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import CRUDLogViewSet

# Create router and register viewset
router = DefaultRouter()
router.register(r'audit-logs', CRUDLogViewSet, basename='audit-log')

urlpatterns = [
    path('', include(router.urls)),
]