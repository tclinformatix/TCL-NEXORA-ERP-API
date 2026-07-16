from rest_framework.routers import DefaultRouter

from accounting.payment_management.views.payment_viewset import PaymentViewSet
from accounting.payment_management.views.lookup_views import PaymentLookupViewSet

router = DefaultRouter()
# Register the more-specific prefix first so `payment/lookups/*` never resolves as `payment/{pk}/`.
router.register(r'payment/lookups', PaymentLookupViewSet, basename='payment-lookup')
router.register(r'payment', PaymentViewSet, basename='payment')
