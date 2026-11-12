from rest_framework.routers import DefaultRouter

from production.mrp.views import MrpViewSet

router = DefaultRouter()
router.register(r'production-mrp', MrpViewSet, basename='production-mrp')
