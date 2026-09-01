"""
Project report routes.

Each report exposes the same three endpoints under its slug::

    GET  reports/<slug>/preview/   JSON sections for the on-screen hub
    GET  reports/<slug>/pdf/       inline PDF (opens in a new browser tab)
    GET  reports/<slug>/excel/     .xlsx download (live formulas + charts)

Mounted at ``/api/project-management/reports/``.

⚠ **Every viewset here must stay mounted.** ``@require_hrm_permission``
registers its feature at import time, and the permission registry resolves the
root URLConf to trigger that import — an unmounted viewset silently vanishes from
the registry and every non-superuser gets a permanent 403 with nothing reporting
why.

⚠ These routes must also be included *before* ``project_management/urls.py``
registers the bare ``r'reports'`` prefix for the planning-and-forecasting report
engine, or the router resolves each slug here as that viewset's ``{pk}``.
"""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .base.lookup_views import ProjectReportLookupViewSet
from .catalogue.views import ProjectReportCatalogueViewSet

# Group A — Project Financials
from .project_pnl.views import ProjectPnLReportViewSet
from .project_cost_ledger.views import ProjectCostLedgerReportViewSet
from .project_cost_summary.views import ProjectCostSummaryReportViewSet
from .project_investment.views import ProjectInvestmentReportViewSet
from .project_billing_revenue.views import ProjectBillingRevenueReportViewSet
from .project_wip.views import ProjectWIPReportViewSet
from .project_retention_advance.views import ProjectRetentionAdvanceReportViewSet
from .project_cashflow.views import ProjectCashflowReportViewSet
from .project_profitability_ranking.views import ProjectProfitabilityRankingReportViewSet

# Group B — Budget & Cost Control
from .project_budget_consumption.views import ProjectBudgetConsumptionReportViewSet
from .project_budget_vs_actual.views import ProjectBudgetVsActualReportViewSet
from .project_budget_versions.views import ProjectBudgetVersionsReportViewSet
from .project_commitments.views import ProjectCommitmentsReportViewSet
from .project_forecast_eac.views import ProjectForecastEACReportViewSet

# Group C — Materials, Procurement & Assets
from .project_material_consumption.views import ProjectMaterialConsumptionReportViewSet
from .project_material_reconciliation.views import ProjectMaterialReconciliationReportViewSet
from .project_procurement_spend.views import ProjectProcurementSpendReportViewSet
from .project_requisition_fulfilment.views import ProjectRequisitionFulfilmentReportViewSet
from .project_equipment_asset.views import ProjectEquipmentAssetReportViewSet

# Group D — Structure, Scope & Progress
from .project_wbs_cost.views import ProjectWBSCostReportViewSet
from .project_progress.views import ProjectProgressReportViewSet
from .project_scorecard.views import ProjectScorecardReportViewSet

app_name = 'project_reports'

router = DefaultRouter()

# Hub metadata (report catalogue + filter option sources)
router.register(r'catalogue', viewset=ProjectReportCatalogueViewSet,
                basename='project-report-catalogue')
router.register(r'lookups', viewset=ProjectReportLookupViewSet,
                basename='project-report-lookups')

# Group A — Project Financials
router.register(r'project-pnl', viewset=ProjectPnLReportViewSet,
                basename='report-project-pnl')
router.register(r'project-cost-ledger', viewset=ProjectCostLedgerReportViewSet,
                basename='report-project-cost-ledger')
router.register(r'project-cost-summary', viewset=ProjectCostSummaryReportViewSet,
                basename='report-project-cost-summary')
router.register(r'project-investment', viewset=ProjectInvestmentReportViewSet,
                basename='report-project-investment')
router.register(r'project-billing-revenue', viewset=ProjectBillingRevenueReportViewSet,
                basename='report-project-billing-revenue')
router.register(r'project-wip', viewset=ProjectWIPReportViewSet,
                basename='report-project-wip')
router.register(r'project-retention-advance', viewset=ProjectRetentionAdvanceReportViewSet,
                basename='report-project-retention-advance')
router.register(r'project-cashflow', viewset=ProjectCashflowReportViewSet,
                basename='report-project-cashflow')
router.register(r'project-profitability-ranking',
                viewset=ProjectProfitabilityRankingReportViewSet,
                basename='report-project-profitability-ranking')

# Group B — Budget & Cost Control
router.register(r'project-budget-consumption', viewset=ProjectBudgetConsumptionReportViewSet,
                basename='report-project-budget-consumption')
router.register(r'project-budget-vs-actual', viewset=ProjectBudgetVsActualReportViewSet,
                basename='report-project-budget-vs-actual')
router.register(r'project-budget-versions', viewset=ProjectBudgetVersionsReportViewSet,
                basename='report-project-budget-versions')
router.register(r'project-commitments', viewset=ProjectCommitmentsReportViewSet,
                basename='report-project-commitments')
router.register(r'project-forecast-eac', viewset=ProjectForecastEACReportViewSet,
                basename='report-project-forecast-eac')

# Group C — Materials, Procurement & Assets
router.register(r'project-material-consumption',
                viewset=ProjectMaterialConsumptionReportViewSet,
                basename='report-project-material-consumption')
router.register(r'project-material-reconciliation',
                viewset=ProjectMaterialReconciliationReportViewSet,
                basename='report-project-material-reconciliation')
router.register(r'project-procurement-spend', viewset=ProjectProcurementSpendReportViewSet,
                basename='report-project-procurement-spend')
router.register(r'project-requisition-fulfilment',
                viewset=ProjectRequisitionFulfilmentReportViewSet,
                basename='report-project-requisition-fulfilment')
router.register(r'project-equipment-asset', viewset=ProjectEquipmentAssetReportViewSet,
                basename='report-project-equipment-asset')

# Group D — Structure, Scope & Progress
router.register(r'project-wbs-cost', viewset=ProjectWBSCostReportViewSet,
                basename='report-project-wbs-cost')
router.register(r'project-progress', viewset=ProjectProgressReportViewSet,
                basename='report-project-progress')
router.register(r'project-scorecard', viewset=ProjectScorecardReportViewSet,
                basename='report-project-scorecard')

urlpatterns = [
    path('', include(router.urls)),
]
