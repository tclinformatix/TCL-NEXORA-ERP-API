from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .project.views import ProjectViewSet
from .project_type.views import ProjectTypeViewSet
from .work_type.views import WorkTypeViewSet
from .work_breakdown.views import WorkBreakdownViewSet
from .project_work.views import ProjectWorksViewSet
from .project_signatory.views import ProjectSignatoryLayerViewSet
from .dashboard.views import DashboardViewSet
from .boq_management.boq_header.views import BOQHeaderViewSet
from .boq_management.boq_header_lineitem.views import BOQHeaderLineItemViewSet
from .budgeting_and_estimation.boq_budgeting_header.views import BOQBudgetingHeaderViewSet
from .budgeting_and_estimation.boq_budgeting_version.views import BOQBudgetVersionViewSet
from .budgeting_and_estimation.boq_budgeting_line.views import BOQBudgetingLineViewSet
# Bulk upload viewsets — see bulk_upload/views/*.py. Registered before their
# base prefix in the router below, or the router resolves "bulk" as a {pk}.
from .bulk_upload.views.work_type_bulk_views import WorkTypeBulkUploadViewSet
from .bulk_upload.views.work_breakdown_bulk_views import WorkBreakdownBulkUploadViewSet
from .bulk_upload.views.project_type_bulk_views import ProjectTypeBulkUploadViewSet
from .bulk_upload.views.project_bulk_views import ProjectBulkUploadViewSet
from .bulk_upload.views.project_work_bulk_views import ProjectWorkBulkUploadViewSet
from .bulk_upload.views.project_master_bulk_views import ProjectMasterBulkUploadViewSet
from .boq_management.bulk_upload.views.boq_header_bulk_views import BOQHeaderBulkUploadViewSet
from .boq_management.bulk_upload.views.boq_item_bulk_views import BOQItemBulkUploadViewSet
from .budgeting_and_estimation.bulk_upload.views.budget_item_bulk_views import (
    BudgetItemBulkUploadViewSet,
)
from .utility_funcs.utility_views import ProjectManagementUtilityViewset
from .reports.boq_budgeting_header.views import BOQBudgetingHeaderReportViewSet
from .reports.boq_item.views import BOQItemStatementReportViewSet
from .reports.work_type.views import WorkTypeReportViewSet
from .reports.work_breakdown.views import WorkBreakdownReportViewSet
from .reports.project_type.views import ProjectTypeReportViewSet
from .reports.project.views import ProjectListReportViewSet
from .reports.project_work.views import ProjectWorksReportViewSet
from .reports.boq_header.views import BOQHeaderReportViewSet
from .reports.boq_line_items.views import BOQLineItemReportViewSet
from .reports.budget_header.views import BudgetHeaderReportViewSet
from .reports.budget_line.views import BudgetLineReportViewSet
from .reports.boq_receipt.views import BOQReceiptExportViewSet
from .reports.budget_receipt.views import BudgetReceiptExportViewSet
from .planning_and_forecasting.calendar_feature.views import CalendarViewSet
from .planning_and_forecasting.project_definition.views import (
    PortfolioViewSet, ProgramViewSet, BusinessUnitViewSet,
    ProjectCategoryViewSet, StrategicGoalViewSet, PlanningProfileViewSet,
    PlanningTemplateViewSet,
)
from .planning_and_forecasting.scope_feature.views import (
    ScopeBaselineViewSet, DeliverableViewSet, ScopeItemViewSet, ScopeChangeRequestViewSet,
)
from .planning_and_forecasting.project_schedule.views import ProjectScheduleViewSet
from .planning_and_forecasting.wbs_feature.views import (
    WBSTaskViewSet, TaskDependencyViewSet, MilestoneViewSet,
)
from .planning_and_forecasting.resource_feature.views import ResourceViewSet, TeamViewSet
from .planning_and_forecasting.skill_feature.views import SkillViewSet
from .planning_and_forecasting.allocation_feature.views import AssignmentViewSet, CapacityViewSet
from .planning_and_forecasting.optimisation_feature.views import RecommendationViewSet
from .planning_and_forecasting.budget_feature.views import (
    ProjectBudgetViewSet, BudgetVersionViewSet, BudgetLineViewSet, BudgetCategoryViewSet,
    CashflowViewSet, RollingForecastViewSet,
)
from .planning_and_forecasting.forecast_feature.views import (
    ScheduleForecastViewSet, DelayEventViewSet, SimulationRunViewSet,
)
from .planning_and_forecasting.risk_feature.views import (
    RiskMatrixConfigViewSet, RiskCategoryViewSet, RiskViewSet, RiskResponseViewSet,
    RiskAnalyticsViewSet, IssueViewSet, AssumptionViewSet, ConstraintViewSet,
    PlanningDependencyViewSet, RootCauseAnalysisViewSet, LessonLearnedViewSet,
)
from .planning_and_forecasting.stakeholder_feature.views import (
    StakeholderViewSet, CommentViewSet, MentionViewSet, NotificationViewSet,
    CommunicationPlanViewSet, CommunicationActivityViewSet,
    MeetingViewSet, MeetingAttendeeViewSet, MeetingActionItemViewSet, DecisionLogViewSet,
    DocumentReviewViewSet, StakeholderEscalationViewSet,
)
from .planning_and_forecasting.quality_feature.views import (
    QualityStandardViewSet, QualityPlanViewSet, AcceptanceCriterionViewSet, DefectViewSet,
    InspectionPlanViewSet, TestPlanViewSet, InspectionViewSet, ChecklistViewSet,
    NCRViewSet, CAPAViewSet, AuditFindingViewSet, QualityKPIViewSet,
)
from .planning_and_forecasting.dashboard_feature.views import (
    KPIThresholdConfigViewSet, DashboardViewSet as PFDashboardViewSet,
    DashboardDefinitionViewSet,
)
from .planning_and_forecasting.report_feature.views import (
    ReportViewSet, ReportDefinitionViewSet, ReportScheduleViewSet,
)
from .planning_and_forecasting.ai_feature.views import (
    FeatureSetViewSet, ForecastModelRegistryViewSet, AIAlertRuleViewSet,
    PredictionViewSet, InsightViewSet,
)
from .planning_and_forecasting.wip_feature.views import WIPViewSet
from .planning_and_forecasting.construction_contract.views import (
    ContractViewSet, ContractMilestoneViewSet,
)
from .planning_and_forecasting.construction_contract.vo_views import VariationOrderViewSet
from .planning_and_forecasting.construction_contract.lookup_views import ConstructionLookupViewSet
from .planning_and_forecasting.construction_contract.subcontract_views import (
    SubcontractPackageViewSet, WorkOrderViewSet, MaterialIssueToSubcontractorViewSet,
)
from .planning_and_forecasting.construction_site.views import WorkMeasurementViewSet
from .planning_and_forecasting.construction_site.site_exec_views import (
    MaterialReconciliationViewSet, EquipmentLogViewSet, DailyProgressReportViewSet, ProductivityNormViewSet,
)
from .planning_and_forecasting.construction_billing.finance_views import (
    RetentionLedgerViewSet, AdvancePaymentViewSet, PriceEscalationViewSet,
)
from .planning_and_forecasting.construction_billing.ipc_views import InterimPaymentCertificateViewSet
from .planning_and_forecasting.construction_billing.revenue_recognition_views import RevenueRecognitionViewSet
from .planning_and_forecasting.construction_billing.ra_bill_views import SubcontractorRABillViewSet
from .planning_and_forecasting.utils.utils import UtilsViewSet

# Create a router
router = DefaultRouter()

# Bulk-upload prefixes MUST be registered BEFORE their base prefix, or the
# router resolves "bulk"/"master-bulk" as a {pk} and every bulk route 404s —
# same trap as inventory_management/urls.py.
router.register(r'work-types/bulk', WorkTypeBulkUploadViewSet, basename='work-type-bulk')
router.register(r'work-breakdowns/bulk', WorkBreakdownBulkUploadViewSet, basename='work-breakdown-bulk')
router.register(r'project-types/bulk', ProjectTypeBulkUploadViewSet, basename='project-type-bulk')
router.register(r'projects/master-bulk', ProjectMasterBulkUploadViewSet, basename='project-master-bulk')
router.register(r'projects/bulk', ProjectBulkUploadViewSet, basename='project-bulk')
router.register(r'project-works/bulk', ProjectWorkBulkUploadViewSet, basename='project-work-bulk')
router.register(r'boq-management/boq-header/bulk', BOQHeaderBulkUploadViewSet, basename='boq-header-bulk')
router.register(
    r'boq-management/boq-header-line-items/bulk', BOQItemBulkUploadViewSet,
    basename='boq-header-line-items-bulk',
)
router.register(
    r'budgeting-and-estimation/boq-budgeting-line/bulk', BudgetItemBulkUploadViewSet,
    basename='boq-budgeting-line-bulk',
)

# Register viewsets
router.register(r'project-types', ProjectTypeViewSet, basename='project-type')
router.register(r'work-types', WorkTypeViewSet, basename='work-type')
router.register(r'work-breakdowns', WorkBreakdownViewSet, basename='work-breakdown')
router.register(r'projects', ProjectViewSet, basename='project')
router.register(r'project-works', ProjectWorksViewSet, basename='project-work')
router.register(r'project-signatory-layers', ProjectSignatoryLayerViewSet, basename='project-signatory-layer')
router.register(r'dashboard', DashboardViewSet, basename='dashboard')
router.register(r'boq-management/boq-header',BOQHeaderViewSet,basename='boq-header')
router.register(r'boq-management/boq-header-line-items',BOQHeaderLineItemViewSet,basename='boq-header-line-items')
router.register(r'budgeting-and-estimation/boq-budgeting-header',BOQBudgetingHeaderViewSet,basename='boq-budgeting-header')
router.register(r'budgeting-and-estimation/boq-budgeting-version',BOQBudgetVersionViewSet,basename='boq-budget-version')
router.register(r'budgeting-and-estimation/boq-budgeting-line',BOQBudgetingLineViewSet,basename='boq-budgeting-line')

router.register(r'project-management-utils',ProjectManagementUtilityViewset,basename='project-management-utils')
router.register(r'reports/boq-budgeting-header', BOQBudgetingHeaderReportViewSet, basename='report-boq-budgeting-header')
router.register(r'reports/boq-item-statement', BOQItemStatementReportViewSet, basename='report-boq-item-statement')

# Feature-level list/master reports (PDF + Excel) — the declarative section
# engine in reports/base, one module per list page, mirroring how
# inventory_management wires its own list reports.
router.register(r'reports/work-types', WorkTypeReportViewSet, basename='report-work-type')
router.register(r'reports/work-breakdowns', WorkBreakdownReportViewSet, basename='report-work-breakdown')
router.register(r'reports/project-types', ProjectTypeReportViewSet, basename='report-project-type')
router.register(r'reports/projects', ProjectListReportViewSet, basename='report-project')
router.register(r'reports/project-works', ProjectWorksReportViewSet, basename='report-project-work')
router.register(r'reports/boq-headers', BOQHeaderReportViewSet, basename='report-boq-header')
router.register(r'reports/boq-items', BOQLineItemReportViewSet, basename='report-boq-item')
router.register(r'reports/budget-headers', BudgetHeaderReportViewSet, basename='report-budget-header')
router.register(r'reports/budget-items', BudgetLineReportViewSet, basename='report-budget-item')

# Single-record "receipt" PDFs (BOQ header / budget version), reusing the
# document-receipt engine from inventory_management.reports.base.
router.register(r'reports/boq-receipt', BOQReceiptExportViewSet, basename='report-boq-receipt')
router.register(r'reports/budget-receipt', BudgetReceiptExportViewSet, basename='report-budget-receipt')

# ---- Planning & Forecasting (Phase 1) ----
router.register(r'planning/utility', UtilsViewSet, basename='utils')
router.register(r'planning/calendars', CalendarViewSet, basename='planning-calendar')
router.register(r'planning/portfolios', PortfolioViewSet, basename='planning-portfolio')
router.register(r'planning/programs', ProgramViewSet, basename='planning-program')
router.register(r'planning/business-units', BusinessUnitViewSet, basename='planning-business-unit')
router.register(r'planning/categories', ProjectCategoryViewSet, basename='planning-category')
router.register(r'planning/strategic-goals', StrategicGoalViewSet, basename='planning-strategic-goal')
router.register(r'planning/projects', PlanningProfileViewSet, basename='planning-project-profile')
router.register(r'planning/templates', PlanningTemplateViewSet, basename='planning-template')
router.register(r'planning/scope', ScopeBaselineViewSet, basename='planning-scope')
router.register(r'planning/deliverables', DeliverableViewSet, basename='planning-deliverable')
router.register(r'planning/scope-items', ScopeItemViewSet, basename='planning-scope-item')
router.register(r'planning/scope-change-requests', ScopeChangeRequestViewSet, basename='planning-scope-cr')
router.register(r'planning/schedules', ProjectScheduleViewSet, basename='planning-schedule')
router.register(r'planning/wbs', WBSTaskViewSet, basename='planning-wbs')
router.register(r'planning/dependencies', TaskDependencyViewSet, basename='planning-dependency')
router.register(r'planning/milestones', MilestoneViewSet, basename='planning-milestone')

# ---- Resource Planning (Phase 2) ----
router.register(r'resource-planning/resources', ResourceViewSet, basename='resource-planning-resource')
router.register(r'resource-planning/teams', TeamViewSet, basename='resource-planning-team')
router.register(r'resource-planning/skills', SkillViewSet, basename='resource-planning-skill')
router.register(r'resource-planning/assignments', AssignmentViewSet, basename='resource-planning-assignment')
router.register(r'resource-planning/capacity', CapacityViewSet, basename='resource-planning-capacity')
router.register(r'resource-planning/recommendations', RecommendationViewSet, basename='resource-planning-recommendation')

# ---- Budget Planning (Phase 3) ----
router.register(r'budget-planning/budgets', ProjectBudgetViewSet, basename='budget-planning-budget')
router.register(r'budget-planning/versions', BudgetVersionViewSet, basename='budget-planning-version')
router.register(r'budget-planning/lines', BudgetLineViewSet, basename='budget-planning-line')
router.register(r'budget-planning/categories', BudgetCategoryViewSet, basename='budget-planning-category')
router.register(r'budget-planning/cashflow', CashflowViewSet, basename='budget-planning-cashflow')
router.register(r'budget-planning/rolling-forecast', RollingForecastViewSet, basename='budget-planning-rolling-forecast')

# ---- Schedule Forecast Engine (Phase 4) ----
router.register(r'forecast/schedules', ScheduleForecastViewSet, basename='forecast-schedule')
router.register(r'forecast/delay-events', DelayEventViewSet, basename='forecast-delay-event')
router.register(r'forecast/simulations', SimulationRunViewSet, basename='forecast-simulation')

# ---- Risk Management (Phase 5) ----
router.register(r'risk/matrix-config', RiskMatrixConfigViewSet, basename='risk-matrix-config')
router.register(r'risk/categories', RiskCategoryViewSet, basename='risk-category')
router.register(r'risk/register', RiskViewSet, basename='risk-register')
router.register(r'risk/responses', RiskResponseViewSet, basename='risk-response')
router.register(r'risk/analytics', RiskAnalyticsViewSet, basename='risk-analytics')
router.register(r'risk/issues', IssueViewSet, basename='risk-issue')
router.register(r'risk/assumptions', AssumptionViewSet, basename='risk-assumption')
router.register(r'risk/constraints', ConstraintViewSet, basename='risk-constraint')
router.register(r'risk/dependencies', PlanningDependencyViewSet, basename='risk-dependency')
router.register(r'risk/rca', RootCauseAnalysisViewSet, basename='risk-rca')
router.register(r'risk/lessons', LessonLearnedViewSet, basename='risk-lesson')

# ---- Stakeholder Management (Phase 6) ----
router.register(r'stakeholders/register', StakeholderViewSet, basename='stakeholder-register')
# Module-wide generic engagement services (any phase's entity can use them)
router.register(r'pf/comments', CommentViewSet, basename='pf-comment')
router.register(r'pf/mentions', MentionViewSet, basename='pf-mention')
router.register(r'pf/notifications', NotificationViewSet, basename='pf-notification')
router.register(r'stakeholders/communication-plans', CommunicationPlanViewSet, basename='stakeholder-communication-plan')
router.register(r'stakeholders/communication-activities', CommunicationActivityViewSet, basename='stakeholder-communication-activity')
router.register(r'stakeholders/meetings', MeetingViewSet, basename='stakeholder-meeting')
router.register(r'stakeholders/meeting-attendees', MeetingAttendeeViewSet, basename='stakeholder-meeting-attendee')
router.register(r'stakeholders/meeting-action-items', MeetingActionItemViewSet, basename='stakeholder-meeting-action-item')
router.register(r'stakeholders/decisions', DecisionLogViewSet, basename='stakeholder-decision')
router.register(r'stakeholders/document-reviews', DocumentReviewViewSet, basename='stakeholder-document-review')
router.register(r'stakeholders/escalations', StakeholderEscalationViewSet, basename='stakeholder-escalation')

# ---- Quality Planning (Phase 7) ----
router.register(r'quality/standards', QualityStandardViewSet, basename='quality-standard')
router.register(r'quality/plans', QualityPlanViewSet, basename='quality-plan')
router.register(r'quality/acceptance-criteria', AcceptanceCriterionViewSet, basename='quality-acceptance-criterion')
router.register(r'quality/defects', DefectViewSet, basename='quality-defect')
router.register(r'quality/inspection-plans', InspectionPlanViewSet, basename='quality-inspection-plan')
router.register(r'quality/test-plans', TestPlanViewSet, basename='quality-test-plan')
router.register(r'quality/inspections', InspectionViewSet, basename='quality-inspection')
router.register(r'quality/checklists', ChecklistViewSet, basename='quality-checklist')
router.register(r'quality/ncrs', NCRViewSet, basename='quality-ncr')
router.register(r'quality/capa', CAPAViewSet, basename='quality-capa')
router.register(r'quality/audit-findings', AuditFindingViewSet, basename='quality-audit-finding')
router.register(r'quality/kpis', QualityKPIViewSet, basename='quality-kpi')

# Phase 8 — Dashboard Engine
router.register(r'dashboard/thresholds', KPIThresholdConfigViewSet, basename='pf-dashboard-threshold')
router.register(r'dashboard/cockpit', PFDashboardViewSet, basename='pf-dashboard')
router.register(r'dashboard/definitions', DashboardDefinitionViewSet, basename='pf-dashboard-definition')

# Phase 9 — Reporting Engine
router.register(r'reports', ReportViewSet, basename='pf-report')
router.register(r'reports/definitions', ReportDefinitionViewSet, basename='pf-report-definition')
router.register(r'reports/schedules', ReportScheduleViewSet, basename='pf-report-schedule')

# Phase 10 — AI Forecast Engine
router.register(r'ai/feature-sets', FeatureSetViewSet, basename='pf-ai-feature-set')
router.register(r'ai/model-registry', ForecastModelRegistryViewSet, basename='pf-ai-model-registry')
router.register(r'ai/alert-rules', AIAlertRuleViewSet, basename='pf-ai-alert-rule')
router.register(r'ai/predictions', PredictionViewSet, basename='pf-ai-prediction')
router.register(r'ai/insights', InsightViewSet, basename='pf-ai-insight')

# Phase 11 — Construction Contract, Site Execution & WIP
router.register(r'wip', WIPViewSet, basename='pf-wip')
router.register(r'construction/lookups', ConstructionLookupViewSet, basename='construction-lookup')
router.register(r'construction/contracts', ContractViewSet, basename='construction-contract')
router.register(r'construction/contract-milestones', ContractMilestoneViewSet, basename='construction-contract-milestone')
router.register(r'construction/variation-orders', VariationOrderViewSet, basename='construction-vo')
router.register(r'construction/subcontract-packages', SubcontractPackageViewSet, basename='construction-subcontract-package')
router.register(r'construction/work-orders', WorkOrderViewSet, basename='construction-work-order')
router.register(r'construction/material-to-subcontractor', MaterialIssueToSubcontractorViewSet, basename='construction-material-to-sc')
router.register(r'construction/measurements', WorkMeasurementViewSet, basename='construction-measurement')
router.register(r'construction/retention-ledger', RetentionLedgerViewSet, basename='construction-retention')
router.register(r'construction/advances', AdvancePaymentViewSet, basename='construction-advance')
router.register(r'construction/escalation', PriceEscalationViewSet, basename='construction-escalation')
router.register(r'construction/ipc', InterimPaymentCertificateViewSet, basename='construction-ipc')
router.register(r'construction/revenue-recognition', RevenueRecognitionViewSet, basename='construction-revrec')
router.register(r'construction/ra-bills', SubcontractorRABillViewSet, basename='construction-ra-bill')
router.register(r'construction/material-reconciliation', MaterialReconciliationViewSet, basename='construction-material-reconciliation')
router.register(r'construction/equipment-logs', EquipmentLogViewSet, basename='construction-equipment-log')
router.register(r'construction/daily-progress-reports', DailyProgressReportViewSet, basename='construction-dpr')
router.register(r'construction/productivity-norms', ProductivityNormViewSet, basename='construction-productivity-norm')

app_name = 'project_management'

urlpatterns = [
    # The analytical reporting hub (catalogue, lookups and the 22 cross-module
    # reports) is mounted ahead of the router on purpose. The router below
    # registers a bare `reports` prefix for the planning-and-forecasting report
    # engine, which would otherwise swallow every `reports/<slug>/` here as that
    # viewset's `{pk}`. A path this include does not match simply falls through
    # to the router, so the master-data report routes registered there
    # (`reports/work-types`, `reports/projects`, …) keep working unchanged.
    path('reports/', include('project_management.reports.urls')),
    path('', include(router.urls)),
]