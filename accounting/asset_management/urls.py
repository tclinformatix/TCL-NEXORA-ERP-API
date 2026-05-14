"""
Asset Management URL Configuration
====================================

Base prefix (set in accounting/urls.py): /accounting/

GL Config (maps GL accounts to asset categories)
-------------------------------------------------
  GET    /accounting/gl-config/fetch-configs/               List (filter: search)
  GET    /accounting/gl-config/{id}/get-config/             Detail by config id
  GET    /accounting/gl-config/{id}/get-config-for-category/ Detail by category id
  POST   /accounting/gl-config/create-config/               Create
  PUT    /accounting/gl-config/{id}/update-config/          Update
  GET    /accounting/gl-config/depreciation-methods/        Method & convention choices

Depreciation Book & Schedule
-----------------------------
  GET    /accounting/dep-book/fetch-books/?asset_id=  List books for an asset
  GET    /accounting/dep-book/{id}/get-book/          Book detail
  POST   /accounting/dep-book/create-book/            Create (body: asset_id + book fields)
  POST   /accounting/dep-book/{id}/generate-schedule/ Generate / regenerate schedule
  GET    /accounting/dep-book/{id}/get-schedule/      Get full schedule
  POST   /accounting/dep-book/{id}/post-period/       Post a single or all period lines
  POST   /accounting/dep-book/{id}/update-uop-units/  Set units_in_period for UOP line

Asset Events
------------
  POST   /accounting/asset-event/record-acquisition/   Record acquisition
  GET    /accounting/asset-event/{id}/get-acquisition/  Get acquisition for asset
  POST   /accounting/asset-event/record-disposal/      Record disposal
  GET    /accounting/asset-event/{id}/get-disposal/    Get disposal for asset
  POST   /accounting/asset-event/record-revaluation/   Record revaluation
  GET    /accounting/asset-event/{id}/get-revaluations/ Revaluations for asset
  POST   /accounting/asset-event/record-impairment/    Record impairment
  GET    /accounting/asset-event/{id}/get-impairments/ Impairments for asset
  POST   /accounting/asset-event/record-transfer/      Record transfer
  GET    /accounting/asset-event/{id}/get-transfers/   Transfers for asset
  POST   /accounting/asset-event/record-revision/      Record depreciation revision
  GET    /accounting/asset-event/{id}/get-revisions/   Revisions for book (id = book_id)
  POST   /accounting/asset-event/batch-post-period/    Batch-post all company depreciation for period
"""

from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .views.asset_category_viewset import AssetCategoryGLConfigViewSet
from .views.depreciation_book_viewset import DepreciationBookViewSet
from .views.asset_event_viewset import AssetEventViewSet

router = DefaultRouter()

router.register(r'gl-config',  AssetCategoryGLConfigViewSet, basename='gl-config')
router.register(r'dep-book',   DepreciationBookViewSet,       basename='dep-book')
router.register(r'asset-event', AssetEventViewSet,            basename='asset-event')

urlpatterns = [
    path('', include(router.urls)),
]
