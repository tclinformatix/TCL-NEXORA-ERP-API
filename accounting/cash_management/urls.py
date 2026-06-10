from rest_framework.routers import DefaultRouter

from accounting.cash_management.views.cash_viewset import CashManagementViewSet

router = DefaultRouter()
router.register(r'cash-management', CashManagementViewSet, basename='cash-management')
