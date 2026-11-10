from rest_framework.routers import DefaultRouter

from production.production_setup.views import ProductionAccountingConfigViewSet, RoutingViewSet, WorkCenterViewSet

router = DefaultRouter()
router.register(r'production-config', ProductionAccountingConfigViewSet, basename='production-config')
router.register(r'work-centers', WorkCenterViewSet, basename='work-centers')
router.register(r'routings', RoutingViewSet, basename='routings')
