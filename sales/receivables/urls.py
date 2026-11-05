from rest_framework.routers import DefaultRouter

from sales.receivables.views import (
    CollectionsViewSet, ReceivablesViewSet, WithholdingCertificateViewSet, WriteOffViewSet,
)

router = DefaultRouter()
router.register(r'collections', CollectionsViewSet, basename='collections')
router.register(r'withholding-certificates', WithholdingCertificateViewSet, basename='withholding-certificates')
router.register(r'write-offs', WriteOffViewSet, basename='write-offs')
router.register(r'receivables', ReceivablesViewSet, basename='receivables')
