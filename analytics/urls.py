"""
ERP analytics routes.

⚠ Must stay mounted in `nexora_erp/urls.py`. The `@require_hrm_permission`
decorators in this app register their (feature, action) pairs into
`permission_manager/registry.py` at IMPORT time, and the registry is what
`export_permission_registry` ships to HRM so the permissions can be granted at
all. Unmounting the app does not just hide the endpoints -- it makes
`approval-center` ungrantable, and the screen goes dark for everyone with no
error to explain why.
"""
from django.urls import include, path
from rest_framework.routers import DefaultRouter

from analytics.approvals.views import ApprovalCenterViewSet
from analytics.finance.views import FinanceAnalyticsViewSet
from analytics.inventory.views import InventoryAnalyticsViewSet
from analytics.procurement.views import ProcurementAnalyticsViewSet
from analytics.sales.views import SalesAnalyticsViewSet
from analytics.production.views import ProductionAnalyticsViewSet
from analytics.scope.views import AnalyticsScopeViewSet

app_name = 'analytics'

router = DefaultRouter()
router.register(r'approvals', ApprovalCenterViewSet, basename='approval-center')

urlpatterns = [
    # Explicit rather than a router action: this is a singleton, and
    # `/api/analytics/scope/` reads better than the `/scope/scope/` a router
    # would produce.
    path('scope/', AnalyticsScopeViewSet.as_view({'get': 'scope'}),
         name='analytics-scope'),
    path('finance/summary/', FinanceAnalyticsViewSet.as_view({'get': 'summary'}),
         name='analytics-finance-summary'),
    path('finance/series/', FinanceAnalyticsViewSet.as_view({'get': 'series'}),
         name='analytics-finance-series'),
    path('finance/attention/', FinanceAnalyticsViewSet.as_view({'get': 'attention'}),
         name='analytics-finance-attention'),
    path('finance/cashflow/', FinanceAnalyticsViewSet.as_view({'get': 'cashflow'}),
         name='analytics-finance-cashflow'),
    path('finance/cashflow-series/',
         FinanceAnalyticsViewSet.as_view({'get': 'cashflow_series'}),
         name='analytics-finance-cashflow-series'),
    path('finance/cash-position/',
         FinanceAnalyticsViewSet.as_view({'get': 'cash_position'}),
         name='analytics-finance-cash-position'),
    path('finance/cash-forecast/',
         FinanceAnalyticsViewSet.as_view({'get': 'cash_forecast'}),
         name='analytics-finance-cash-forecast'),
    path('finance/margins/', FinanceAnalyticsViewSet.as_view({'get': 'margins'}),
         name='analytics-finance-margins'),
    path('finance/ap-ageing/', FinanceAnalyticsViewSet.as_view({'get': 'ap_ageing'}),
         name='analytics-finance-ap-ageing'),
    path('finance/ar-by-party/',
         FinanceAnalyticsViewSet.as_view({'get': 'ar_by_party'}),
         name='analytics-finance-ar-by-party'),
    path('finance/budget-variance/',
         FinanceAnalyticsViewSet.as_view({'get': 'budget_variance'}),
         name='analytics-finance-budget-variance'),
    path('finance/alerts/', FinanceAnalyticsViewSet.as_view({'get': 'alerts'}),
         name='analytics-finance-alerts'),
    path('finance/position/', FinanceAnalyticsViewSet.as_view({'get': 'position'}),
         name='analytics-finance-position'),
    path('finance/performance/',
         FinanceAnalyticsViewSet.as_view({'get': 'performance'}),
         name='analytics-finance-performance'),
    path('finance/party-balances/',
         FinanceAnalyticsViewSet.as_view({'get': 'party_balances'}),
         name='analytics-finance-party-balances'),
    path('finance/account-balance/',
         FinanceAnalyticsViewSet.as_view({'get': 'account_balance'}),
         name='analytics-finance-account-balance'),
    path('sales/summary/', SalesAnalyticsViewSet.as_view({'get': 'summary'}),
         name='analytics-sales-summary'),
    path('sales/series/', SalesAnalyticsViewSet.as_view({'get': 'series'}),
         name='analytics-sales-series'),
    path('sales/customers/', SalesAnalyticsViewSet.as_view({'get': 'customers'}),
         name='analytics-sales-customers'),
    path('sales/ageing/', SalesAnalyticsViewSet.as_view({'get': 'ageing'}),
         name='analytics-sales-ageing'),
    path('production/summary/', ProductionAnalyticsViewSet.as_view({'get': 'summary'}),
         name='analytics-production-summary'),
    path('production/series/', ProductionAnalyticsViewSet.as_view({'get': 'series'}),
         name='analytics-production-series'),
    path('production/items/', ProductionAnalyticsViewSet.as_view({'get': 'items'}),
         name='analytics-production-items'),
    path('production/work-centers/', ProductionAnalyticsViewSet.as_view({'get': 'work_centers'}),
         name='analytics-production-work-centers'),
    path('inventory/attention/', InventoryAnalyticsViewSet.as_view({'get': 'attention'}),
         name='analytics-inventory-attention'),
    path('inventory/summary/', InventoryAnalyticsViewSet.as_view({'get': 'summary'}),
         name='analytics-inventory-summary'),
    path('inventory/flow/', InventoryAnalyticsViewSet.as_view({'get': 'flow'}),
         name='analytics-inventory-flow'),
    path('inventory/series/', InventoryAnalyticsViewSet.as_view({'get': 'series'}),
         name='analytics-inventory-series'),
    path('inventory/inbound/', InventoryAnalyticsViewSet.as_view({'get': 'inbound'}),
         name='analytics-inventory-inbound'),
    path('inventory/work/', InventoryAnalyticsViewSet.as_view({'get': 'work'}),
         name='analytics-inventory-work'),
    path('procurement/summary/', ProcurementAnalyticsViewSet.as_view({'get': 'summary'}),
         name='analytics-procurement-summary'),
    path('procurement/series/', ProcurementAnalyticsViewSet.as_view({'get': 'series'}),
         name='analytics-procurement-series'),
    path('procurement/attention/', ProcurementAnalyticsViewSet.as_view({'get': 'attention'}),
         name='analytics-procurement-attention'),
    path('procurement/prices/', ProcurementAnalyticsViewSet.as_view({'get': 'prices'}),
         name='analytics-procurement-prices'),
    path('procurement/payables/', ProcurementAnalyticsViewSet.as_view({'get': 'payables'}),
         name='analytics-procurement-payables'),
    path('procurement/work/', ProcurementAnalyticsViewSet.as_view({'get': 'work'}),
         name='analytics-procurement-work'),
    path('', include(router.urls)),
]
