from django.urls import path, include
from rest_framework.routers import DefaultRouter

from inventory_management.manage_material_recieve.views.grn_views import GRNViewSet

app_name = 'manage_material_recieve'

router = DefaultRouter()
router.register(r'grn', viewset=GRNViewSet, basename='grn')

urlpatterns = [
    path('', include(router.urls)),
]
