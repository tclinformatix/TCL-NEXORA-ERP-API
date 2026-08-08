from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .views.requisition_views import RequisitionViewSet
from .views.line_item_views import LineItemViewSet
from .views.analytics_views import RequisitionAnalyticsViewSet
from .utility_funcs.utility_views import RequisitionManagementUtilityViewset
from .reports.requisition.views import RequisitionExportViewSet
from .reports.item_requisition_history.views import ItemRequisitionHistoryExportViewSet
from .requisition_summary.views.daily_requisition_summary_line_item_viewset import DailyRequisitionSummaryLineItemViewset
from .requisition_summary.views.daily_requistion_sumamry_header_viewset import DailyRequisitionSummaryHeaderViewset
from .reports.requisition_summary.daily_site_requisition.views import DailySiteRequisitionExportViewSet
from .reports.requisition_summary.top_sheet.views import TopSheetExportViewSet

router = DefaultRouter()

# Register viewsets with router
router.register(r'requisitions', RequisitionViewSet, basename='requisition')
router.register(r'requisitions-export',RequisitionExportViewSet,basename='requisition-export')
router.register(r'item-requisition-history-export',ItemRequisitionHistoryExportViewSet,basename='item-requisition-history-export')
router.register(r'line-items', LineItemViewSet, basename='line-item')
router.register(r'analytics', RequisitionAnalyticsViewSet, basename='requisition-analytics')
router.register(r'requisition-management-utils',viewset=RequisitionManagementUtilityViewset,basename='requisition-utils')
router.register(r'daily-requisition-summary-line-item',DailyRequisitionSummaryLineItemViewset,basename='daily-requisition-summary-line-item')
router.register(r'daily-requisition-summary-header',DailyRequisitionSummaryHeaderViewset,basename='daily-requisition-summary-header')
router.register(r'daily-site-requisition-export',DailySiteRequisitionExportViewSet,basename='daily-site-requisition-export')
router.register(r'daily-site-requisition-top-sheet-export',TopSheetExportViewSet,basename='daily-site-requisition-top-sheet-export')

urlpatterns = [
    path('reports/', include('requisition_management.reports.urls')),
    path('', include(router.urls)),
]