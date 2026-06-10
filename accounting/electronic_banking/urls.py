from rest_framework.routers import DefaultRouter

from accounting.electronic_banking.views.eft_viewset import EFTInstructionViewSet

router = DefaultRouter()
router.register(r'eft', EFTInstructionViewSet, basename='eft')
