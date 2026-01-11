from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .signatory_layer.erp_signatory_layer_engine.views import ERPSignatoryEngineViewSet

# Create a router
router = DefaultRouter()

# Register viewsets
router.register(r'signatory', ERPSignatoryEngineViewSet, basename='signatory')


app_name = 'project_management'

urlpatterns = [
    path('', include(router.urls)),
]