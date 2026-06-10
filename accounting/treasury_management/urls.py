from rest_framework.routers import DefaultRouter

from accounting.treasury_management.views.treasury_viewset import TreasuryInstrumentViewSet

router = DefaultRouter()
router.register(r'treasury-instrument', TreasuryInstrumentViewSet, basename='treasury-instrument')
