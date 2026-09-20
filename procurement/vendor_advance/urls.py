from django.urls import path, include
from rest_framework.routers import DefaultRouter

from procurement.vendor_advance.views.vendor_advance_views import VendorAdvanceViewSet, VendorAdjustmentViewSet

app_name = 'vendor_advance'

router = DefaultRouter()
router.register(r'vendor-advance', viewset=VendorAdvanceViewSet, basename='vendor-advance')
router.register(r'vendor-adjustment', viewset=VendorAdjustmentViewSet, basename='vendor-adjustment')

urlpatterns = [
    path('', include(router.urls)),
]
