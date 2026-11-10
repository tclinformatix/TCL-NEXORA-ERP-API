from rest_framework.routers import DefaultRouter

from production.bom.views import BillOfMaterialViewSet

router = DefaultRouter()
router.register(r'bom', BillOfMaterialViewSet, basename='bom')
