from rest_framework.routers import DefaultRouter

from production.production_setup.views import ProductionAccountingConfigViewSet

router = DefaultRouter()
router.register(r'production-config', ProductionAccountingConfigViewSet, basename='production-config')
