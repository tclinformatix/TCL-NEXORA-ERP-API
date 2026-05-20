from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .views.requisition_views import RequisitionViewSet
from .views.line_item_views import LineItemViewSet
from .views.analytics_views import RequisitionAnalyticsViewSet
from .utility_funcs.utility_views import RequisitionManagementUtilityViewset
from .reports.requisition.views import RequisitionExportViewSet

router = DefaultRouter()

# Register viewsets with router
router.register(r'requisitions', RequisitionViewSet, basename='requisition')
router.register(r'requisitions-export',RequisitionExportViewSet,basename='requisition-export')
router.register(r'line-items', LineItemViewSet, basename='line-item')
router.register(r'analytics', RequisitionAnalyticsViewSet, basename='requisition-analytics')
router.register(r'requisition-management-utils',viewset=RequisitionManagementUtilityViewset,basename='requisition-utils')

urlpatterns = [
    path('', include(router.urls)),
]