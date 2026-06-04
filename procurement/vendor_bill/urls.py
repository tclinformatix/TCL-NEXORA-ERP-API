from django.urls import path, include
from rest_framework.routers import DefaultRouter

from procurement.vendor_bill.views.vendor_bill_views import VendorBillViewSet

app_name = 'vendor_bill'

router = DefaultRouter()
router.register(r'vendor-bill', viewset=VendorBillViewSet, basename='vendor-bill')

urlpatterns = [
    path('', include(router.urls)),
]
