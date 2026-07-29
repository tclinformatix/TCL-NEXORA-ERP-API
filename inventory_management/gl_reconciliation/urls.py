from django.urls import include, path
from rest_framework.routers import DefaultRouter

from inventory_management.gl_reconciliation.views.gl_reconciliation_views import (
    InventoryControlAccountViewSet, InventoryGLReconciliationViewSet,
)

app_name = 'gl_reconciliation'

router = DefaultRouter()
router.register(r'reconciliation', viewset=InventoryGLReconciliationViewSet,
                basename='inventory-gl-reconciliation')
router.register(r'control-account', viewset=InventoryControlAccountViewSet,
                basename='inventory-control-account')

urlpatterns = [
    path('', include(router.urls)),
]
