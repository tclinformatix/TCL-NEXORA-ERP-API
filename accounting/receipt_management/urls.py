from rest_framework.routers import DefaultRouter

from accounting.receipt_management.views.receipt_viewset import ReceiptViewSet

router = DefaultRouter()
router.register(r'receipt', ReceiptViewSet, basename='receipt')
