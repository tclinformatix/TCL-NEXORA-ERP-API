from rest_framework.routers import DefaultRouter

from accounting.bank_reconciliation.views.reconciliation_viewset import ReconciliationViewSet

router = DefaultRouter()
router.register(r'reconciliation', ReconciliationViewSet, basename='reconciliation')
