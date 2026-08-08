"""
Requisition report routes.

Each report exposes the same three endpoints under its slug::

    GET  reports/<slug>/preview/   JSON sections for the on-screen hub
    GET  reports/<slug>/pdf/       inline PDF (opens in a new browser tab)
    GET  reports/<slug>/excel/     .xlsx download (live formulas + charts)

Mounted at ``/api/requisition-management/reports/``.
"""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .base.lookup_views import RequisitionReportLookupViewSet
from .catalogue.views import RequisitionReportCatalogueViewSet
from .requisition_register.views import RequisitionRegisterReportViewSet
from .line_item_register.views import LineItemRegisterReportViewSet
from .header_summary.views import HeaderSummaryReportViewSet
from .approval_status.views import ApprovalStatusReportViewSet
from .approval_tat.views import ApprovalTATReportViewSet
from .rejected_register.views import RejectedRegisterReportViewSet
from .overdue.views import OverdueReportViewSet
from .budget_utilisation.views import BudgetUtilisationReportViewSet
from .over_budget.views import OverBudgetReportViewSet
from .general_items.views import GeneralItemsReportViewSet
from .fulfilment_status.views import FulfilmentStatusReportViewSet
from .po_traceability.views import POTraceabilityReportViewSet
from .pending_procurement.views import PendingProcurementReportViewSet
from .spend_analysis.views import SpendAnalysisReportViewSet
from .top_items.views import TopItemsReportViewSet
from .trend.views import TrendReportViewSet
from .item_history.views import ItemHistoryReportViewSet
from .requester_activity.views import RequesterActivityReportViewSet

app_name = 'requisition_reports'

router = DefaultRouter()

# Hub metadata (report catalogue + filter option sources)
router.register(r'catalogue', viewset=RequisitionReportCatalogueViewSet,
                basename='requisition-report-catalogue')
router.register(r'lookups', viewset=RequisitionReportLookupViewSet,
                basename='requisition-report-lookups')

# Group A — Registers & Documents
router.register(r'requisition-register', viewset=RequisitionRegisterReportViewSet,
                basename='report-requisition-register')
router.register(r'line-item-register', viewset=LineItemRegisterReportViewSet,
                basename='report-line-item-register')
router.register(r'header-summary', viewset=HeaderSummaryReportViewSet,
                basename='report-header-summary')

# Group B — Approval & Workflow
router.register(r'approval-status', viewset=ApprovalStatusReportViewSet,
                basename='report-approval-status')
router.register(r'approval-tat', viewset=ApprovalTATReportViewSet,
                basename='report-approval-tat')
router.register(r'rejected-register', viewset=RejectedRegisterReportViewSet,
                basename='report-rejected-register')
router.register(r'overdue', viewset=OverdueReportViewSet,
                basename='report-overdue')

# Group C — Budget & BOQ Control
router.register(r'budget-utilisation', viewset=BudgetUtilisationReportViewSet,
                basename='report-budget-utilisation')
router.register(r'over-budget', viewset=OverBudgetReportViewSet,
                basename='report-over-budget')
router.register(r'general-items', viewset=GeneralItemsReportViewSet,
                basename='report-general-items')

# Group D — Fulfilment & Procurement
router.register(r'fulfilment-status', viewset=FulfilmentStatusReportViewSet,
                basename='report-fulfilment-status')
router.register(r'po-traceability', viewset=POTraceabilityReportViewSet,
                basename='report-po-traceability')
router.register(r'pending-procurement', viewset=PendingProcurementReportViewSet,
                basename='report-pending-procurement')

# Group E — Analysis & Trends
router.register(r'spend-analysis', viewset=SpendAnalysisReportViewSet,
                basename='report-spend-analysis')
router.register(r'top-items', viewset=TopItemsReportViewSet,
                basename='report-top-items')
router.register(r'trend', viewset=TrendReportViewSet,
                basename='report-trend')
router.register(r'item-history', viewset=ItemHistoryReportViewSet,
                basename='report-item-history')
router.register(r'requester-activity', viewset=RequesterActivityReportViewSet,
                basename='report-requester-activity')

urlpatterns = [
    path('', include(router.urls)),
]
