from django.urls import path, include
from rest_framework.routers import DefaultRouter

from procurement.vendor_bill.views.vendor_bill_views import VendorBillViewSet
from procurement.vendor_bill.views.lookup_views import VendorBillLookupViewSet

app_name = 'vendor_bill'

router = DefaultRouter()
# Register the more-specific prefix first so `vendor-bill/lookups/*` never resolves as `vendor-bill/{pk}/`.
router.register(r'vendor-bill/lookups', VendorBillLookupViewSet, basename='vendor-bill-lookup')
router.register(r'vendor-bill', viewset=VendorBillViewSet, basename='vendor-bill')

urlpatterns = [
    path('', include(router.urls)),
]
