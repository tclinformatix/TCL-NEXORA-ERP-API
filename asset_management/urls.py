"""
Asset Management URL Configuration
====================================

Root prefix (registered in project urls.py):
    path("asset-management/", include("asset_management.urls", namespace="asset_management"))

Full URL map:
─────────────────────────────────────────────────────────────────────────────────
CATEGORY
  GET    /asset-management/category/list/
  POST   /asset-management/category/create/
  GET    /asset-management/category/{pk}/detail/
  PUT    /asset-management/category/{pk}/update/
  DELETE /asset-management/category/{pk}/delete/

SUB-CATEGORY  (nested under category)
  GET    /asset-management/category/{category_pk}/sub-category/list/
  POST   /asset-management/category/{category_pk}/sub-category/create/
  GET    /asset-management/category/{category_pk}/sub-category/{pk}/detail/
  PUT    /asset-management/category/{category_pk}/sub-category/{pk}/update/
  DELETE /asset-management/category/{category_pk}/sub-category/{pk}/delete/

FIELD REQUIREMENT  (nested under category)
  GET    /asset-management/category/{category_pk}/field-requirement/list/          ?sub_category=<id>
  POST   /asset-management/category/{category_pk}/field-requirement/set/
  POST   /asset-management/category/{category_pk}/field-requirement/bulk-set/
  DELETE /asset-management/category/{category_pk}/field-requirement/{pk}/delete/
  GET    /asset-management/category/{category_pk}/field-requirement/schema/        ?sub_category=<id>

ASSET
  GET    /asset-management/asset/list/                                             ?status=&category=&sub_category=
  POST   /asset-management/asset/create/
  GET    /asset-management/asset/{pk}/detail/
  PUT    /asset-management/asset/{pk}/update/
  DELETE /asset-management/asset/{pk}/delete/
  PATCH  /asset-management/asset/{pk}/change-status/
  POST   /asset-management/asset/{pk}/assign/
  GET    /asset-management/asset/{pk}/assignments/

METER READING  (nested under asset)
  GET    /asset-management/asset/{asset_pk}/meter-reading/list/
  POST   /asset-management/asset/{asset_pk}/meter-reading/create/

WORK LOG  (nested under asset)
  GET    /asset-management/asset/{asset_pk}/work-log/list/
  GET    /asset-management/asset/{asset_pk}/work-log/{pk}/detail/
  POST   /asset-management/asset/{asset_pk}/work-log/create/
  PUT    /asset-management/asset/{asset_pk}/work-log/{pk}/update/
  DELETE /asset-management/asset/{asset_pk}/work-log/{pk}/delete/

FUEL LOG  (nested under asset)
  GET    /asset-management/asset/{asset_pk}/fuel-log/list/
  GET    /asset-management/asset/{asset_pk}/fuel-log/{pk}/detail/
  POST   /asset-management/asset/{asset_pk}/fuel-log/create/
  DELETE /asset-management/asset/{asset_pk}/fuel-log/{pk}/delete/
  GET    /asset-management/asset/{asset_pk}/fuel-log/summary/

MAINTENANCE PLAN  (nested under asset)
  GET    /asset-management/asset/{asset_pk}/maintenance-plan/list/
  GET    /asset-management/asset/{asset_pk}/maintenance-plan/{pk}/detail/
  POST   /asset-management/asset/{asset_pk}/maintenance-plan/create/
  PUT    /asset-management/asset/{asset_pk}/maintenance-plan/{pk}/update/
  DELETE /asset-management/asset/{asset_pk}/maintenance-plan/{pk}/delete/

WORK ORDER  (nested under asset)
  GET    /asset-management/asset/{asset_pk}/work-order/list/
  GET    /asset-management/asset/{asset_pk}/work-order/{pk}/detail/
  POST   /asset-management/asset/{asset_pk}/work-order/create/
  PUT    /asset-management/asset/{asset_pk}/work-order/{pk}/update/
  PATCH  /asset-management/asset/{asset_pk}/work-order/{pk}/change-status/
  POST   /asset-management/asset/{asset_pk}/work-order/{pk}/add-part/
  DELETE /asset-management/asset/{asset_pk}/work-order/{pk}/remove-part/{part_pk}/

GL POSTING  (nested under asset)
  POST   /asset-management/asset/{asset_pk}/posting/post-acquisition/
  POST   /asset-management/asset/{asset_pk}/posting/post-depreciation/
  POST   /asset-management/asset/{asset_pk}/posting/post-fuel/
  POST   /asset-management/asset/{asset_pk}/posting/post-maintenance/
  POST   /asset-management/asset/{asset_pk}/posting/post-disposal/
  GET    /asset-management/asset/{asset_pk}/posting/gl-links/
─────────────────────────────────────────────────────────────────────────────────
"""
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from rest_framework_nested import routers as nested_routers

from .views.asset_category_viewset import AssetCategoryViewset
from .views.asset_subcategory_viewset import AssetSubCategoryViewset
from .views.asset_field_requirement_viewset import AssetFieldRequirementViewSet
from .views.asset_viewset import AssetViewSet
# from .views.asset_meter_worklog_views import AssetMeterReadingViewSet,AssetWorkLogViewSet
from .views.asset_meter_log_viewset import AssetMeterLogViewset
from .views.asset_fuel_log_viewset import AssetFuelLogViewset
from .views.asset_maintenance_plan_viewset import AssetMaintenancePlanViewSet
from .views.asset_posting_viewset import AssetPostingViewSet
from .utility_views.utility_views import AssetManagementUtilityViewset
from .views.my_asset_request_viewset import MyAssetRequestViewset
from .views.asset_request_viewset import AssetRequestViewset
from .views.asset_sub_category_approval_level_viewset import AssetSubCategoryApprovalLevelViewset
from .views.asset_assignment_viewset import AssetAssignmentViewset
from .views.asset_return_request_viewset import AssetReturnRequestViewset
from .views.my_asset_return_request_viewset import MyAssetReturnRequestViewset

app_name='asset_management'

root_router=DefaultRouter()
root_router.register(r"category",AssetCategoryViewset,basename='asset-category')
root_router.register(r"sub-category", AssetSubCategoryViewset,basename='sub-category')
# ─────────────────────────────────────────────────────────────────────────────
# NESTED UNDER /category/{category_pk}/
# ─────────────────────────────────────────────────────────────────────────────
category_router = nested_routers.NestedDefaultRouter(root_router, r"category", lookup="category")
subcategory_router = nested_routers.NestedDefaultRouter(root_router, r"sub-category", lookup="sub_category")

# Sub-categories
category_router.register(
    r"sub-category",
    AssetSubCategoryViewset,
    basename="asset-sub-category",
)

# Field requirements + schema
category_router.register(
    r"field-requirement",
    AssetFieldRequirementViewSet,
    basename="asset-field-requirement",
)

subcategory_router.register(
    r"field-requirement",
    AssetFieldRequirementViewSet,
    basename="asset-field-requirement"
)

root_router.register(r"asset",AssetViewSet,basename="asset")
root_router.register(r"my-asset-request",MyAssetRequestViewset,basename="my-asset-request")
root_router.register(r"asset-request",AssetRequestViewset,basename="asset-request")
root_router.register(r"asset-return-request",AssetReturnRequestViewset,basename="asset-return=request")
root_router.register(r"my-asset-return-request",MyAssetReturnRequestViewset,basename="my-asset-return=request")
root_router.register(r"asset-sub-category-approval-level",AssetSubCategoryApprovalLevelViewset,basename="asset-sub-category-approval-level")
root_router.register(r"asset-assignment",AssetAssignmentViewset,basename="asset-assignment")
root_router.register(r"asset-meter-log",AssetMeterLogViewset,basename="asset_meter_log")
root_router.register(r"asset-fuel-log",AssetFuelLogViewset,basename="asset_fuel_log")

# ─────────────────────────────────────────────────────────────────────────────
# NESTED UNDER /asset/{asset_pk}/
# ─────────────────────────────────────────────────────────────────────────────
asset_router = nested_routers.NestedDefaultRouter(root_router, r"asset", lookup="asset")

# Meter readings
# asset_router.register(
#     r"meter-reading",
#     AssetMeterReadingViewSet,
#     basename="asset-meter-reading",
# )
# Worklog
# asset_router.register(
#     r"work-log", 
#     AssetWorkLogViewSet, 
#     basename="asset-work-log"
# )

# asset_router.register(
#     r"fuel-log", 
#     AssetFuelLogViewSet, 
#     basename="asset-fuel-log"
# )

asset_router.register(
    r"maintenance-plan",
    AssetMaintenancePlanViewSet,
    basename="asset-maintenance-plan"
)

asset_router.register(
    r"posting", 
    AssetPostingViewSet, 
    basename="asset-posting"
)

root_router.register(r'utils',AssetManagementUtilityViewset,basename='utils')



urlpatterns = [
    path("",include(root_router.urls)),
    path("", include(category_router.urls)),
    path("", include(asset_router.urls)),
    path("", include(subcategory_router.urls)),
]


