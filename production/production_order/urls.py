from rest_framework.routers import DefaultRouter

from production.production_order.views import ProductionOrderViewSet

router = DefaultRouter()
router.register(r'production-orders', ProductionOrderViewSet, basename='production-orders')
