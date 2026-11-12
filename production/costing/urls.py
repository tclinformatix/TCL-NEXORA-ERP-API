from rest_framework.routers import DefaultRouter

from production.costing.views import ProductionCostingViewSet

router = DefaultRouter()
router.register(r'production-costing', ProductionCostingViewSet, basename='production-costing')
