from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .signatory_layer.erp_signatory_engine.views import ERPSignatoryEngineViewSet
from .signatory_layer.erp_signatory_layer.views import ERPSignatoryLayerViewSet

# Create a router
router = DefaultRouter()

# Register viewsets
router.register(r'signatory-engine', ERPSignatoryEngineViewSet, basename='signatory')
router.register(r'signatory-layer', ERPSignatoryLayerViewSet, basename='signatory-layer')


app_name = 'project_management'

urlpatterns = [
    path('', include(router.urls)),
]