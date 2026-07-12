from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .views.vendor_views import VendorViewSet
from .views.vendor_type_views import VendorTypeViewSet

router = DefaultRouter()

app_name = 'vendor_management'

router.register(r'vendors', VendorViewSet, basename='vendors')
router.register(r'vendor-types', VendorTypeViewSet, basename='vendor-types')

"""
VENDOR MANAGEMENT API
=====================
Mounted at /api/vendor-management/

Vendors            (permission resource: 'supplier')
  GET    vendors/fetch-vendors/                 (paginated; filters: search, country, is_foreign, is_active, type_code)
  GET    vendors/{id}/get-vendor/
  POST   vendors/create-vendor/
  PUT    vendors/{id}/update-vendor/
  DELETE vendors/{id}/delete-vendor/
  GET    vendors/dropdown/                       -> [{id, vendor_name, supplier_name}]
  POST   vendors/{id}/assign-type/               body: {vendor_type: <id|code>, values: {...}}
  POST   vendors/{id}/remove-type/               body: {assignment_id}
  GET    vendors/{id}/capabilities/
  POST   vendors/{id}/add-capability/            body: capability + optional sync_to_item_supplier
  POST   vendors/{id}/update-capability/         body: {capability_id, ...}
  POST   vendors/{id}/remove-capability/         body: {capability_id}
  GET    vendors/items-dropdown/                 (?is_service, ?search)
  GET    vendors/categories-dropdown/
  GET    vendors/{id}/get-vendor-history/
  GET    vendors/get-vendor-model-history/

Vendor Types       (permission resource: 'vendor-type')
  GET    vendor-types/fetch-types/
  GET    vendor-types/dropdown/
  GET    vendor-types/{id}/get-type/
  POST   vendor-types/create-type/
  PUT    vendor-types/{id}/update-type/
  DELETE vendor-types/{id}/delete-type/
  POST   vendor-types/{id}/upsert-attribute/     body: attribute (+ optional attribute_id to update)
  POST   vendor-types/{id}/delete-attribute/     body: {attribute_id}
  GET    vendor-types/{id}/get-vendor-type-history/
  GET    vendor-types/get-vendor-type-model-history/
"""

urlpatterns = [
    path('', include(router.urls)),
]
