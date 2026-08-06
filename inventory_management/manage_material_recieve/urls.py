from django.urls import path, include
from rest_framework.routers import DefaultRouter

from inventory_management.manage_material_recieve.views.grn_views import GRNViewSet
from inventory_management.manage_material_recieve.views.lookup_views import GRNLookupViewSet
from inventory_management.manage_material_recieve.bulk_upload.views.grn_bulk_views import (
    GRNBulkUploadViewSet,
)
from inventory_management.manage_material_recieve.reports.grn_receipt.views import (
    GRNReceiptExportViewSet,
)

app_name = 'manage_material_recieve'

router = DefaultRouter()
# The bulk/lookups prefixes MUST be registered before the base prefix, or the router
# resolves "bulk"/"lookups" as a {pk} and every one of those routes 404s — the same
# trap documented in `material_issue/urls.py`.
router.register(r'grn/lookups', viewset=GRNLookupViewSet, basename='grn-lookups')
router.register(r'grn/bulk', viewset=GRNBulkUploadViewSet, basename='grn-bulk')
# A sibling prefix, not `grn/export` — that would be resolved as `grn/{pk}` too.
router.register(r'grn-export', viewset=GRNReceiptExportViewSet, basename='grn-export')
router.register(r'grn', viewset=GRNViewSet, basename='grn')

urlpatterns = [
    path('', include(router.urls)),
]
