from rest_framework.routers import DefaultRouter

from production.execution.views import OperationLogViewSet, ProductionIssueViewSet, ProductionReceiptViewSet

router = DefaultRouter()
router.register(r'production-issues', ProductionIssueViewSet, basename='production-issues')
router.register(r'operation-logs', OperationLogViewSet, basename='operation-logs')
router.register(r'production-receipts', ProductionReceiptViewSet, basename='production-receipts')
