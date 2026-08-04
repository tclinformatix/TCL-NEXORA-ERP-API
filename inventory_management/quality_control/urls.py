from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .bulk_upload.views.qc_bulk_views import QCBulkUploadViewSet
from .reports.qc_receipt.views import QCReceiptExportViewSet
from .views.qc_views import QCInspectionViewSet

router = DefaultRouter()
# The bulk prefix MUST be registered before the base prefix, or the router resolves
# "bulk" as a {pk} and every bulk route 404s — the same trap documented in
# `material_issue/urls.py`. `qc-export` is a sibling prefix (not `qc/export`), so
# it doesn't fall into that trap, but is registered alongside the others for
# readability.
router.register(r'qc/bulk', viewset=QCBulkUploadViewSet, basename='qc-bulk')
router.register(r'qc-export', viewset=QCReceiptExportViewSet, basename='qc-export')
router.register(r'qc', viewset=QCInspectionViewSet, basename='qc-inspection')

urlpatterns = [
    path('', include(router.urls)),
]
