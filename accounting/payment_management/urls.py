from rest_framework.routers import DefaultRouter

from accounting.payment_management.views.payment_viewset import PaymentViewSet

router = DefaultRouter()
router.register(r'payment', PaymentViewSet, basename='payment')
