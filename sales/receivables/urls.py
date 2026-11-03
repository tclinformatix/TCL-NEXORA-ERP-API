from rest_framework.routers import DefaultRouter

from sales.receivables.views import CollectionsViewSet, WithholdingCertificateViewSet

router = DefaultRouter()
router.register(r'collections', CollectionsViewSet, basename='collections')
router.register(r'withholding-certificates', WithholdingCertificateViewSet, basename='withholding-certificates')
