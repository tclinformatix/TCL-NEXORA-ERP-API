from django.urls import path, include
from rest_framework.routers import DefaultRouter

from inventory_management.material_issue.bulk_upload.views.material_issue_bulk_views import (
    MaterialIssueBulkUploadViewSet,
)
from inventory_management.material_issue.views.material_issue_views import MaterialIssueViewSet
from inventory_management.material_issue.views.lookup_views import MaterialIssueLookupViewSet

app_name = 'material_issue'

router = DefaultRouter()
# `material-issue/lookups` and `material-issue/bulk` MUST be registered BEFORE
# `material-issue`, otherwise the router resolves "lookups" / "bulk" as a {pk} and
# every one of those routes 404s on a bad UUID.
router.register(r'material-issue/lookups', viewset=MaterialIssueLookupViewSet,
                basename='material-issue-lookups')
router.register(r'material-issue/bulk', viewset=MaterialIssueBulkUploadViewSet,
                basename='material-issue-bulk')
router.register(r'material-issue', viewset=MaterialIssueViewSet, basename='material-issue')

urlpatterns = [
    path('', include(router.urls)),
]
