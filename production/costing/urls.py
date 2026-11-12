from rest_framework.routers import DefaultRouter

from production.costing.overhead_views import OverheadTrueUpViewSet
from production.costing.views import ProductionCostingViewSet

router = DefaultRouter()
router.register(r'production-costing', ProductionCostingViewSet, basename='production-costing')
router.register(r'production-overhead', OverheadTrueUpViewSet, basename='production-overhead')
