"""
Django admin registrations for the Planning & Forecasting module.

Gives full database control over every planning model. FKs to large reference
tables (employee/company/project/task snapshots) use ``raw_id_fields`` /
``autocomplete``-free id widgets to keep the admin responsive.
"""
from django.contrib import admin

from .models import (
    # calendar
    Calendar, CalendarWorkday, CalendarHoliday, CalendarShift,
    # definition
    Portfolio, Program, ProgramProject, BusinessUnit, ProjectCategory,
    StrategicGoal, ProjectStrategicAlignment, ProjectPlanningProfile,
    PlanningTemplate, PlanningTemplateItem,
    # scope
    ScopeBaseline, Deliverable, ScopeItem, ScopeChangeRequest, ScopeChangeLine,
    # schedule core
    ProjectSchedule, ScheduleTask, TaskDependency, ResourceAssignment,
    Milestone, TaskProgressLog, ForecastSnapshot, TaskBaselineSnapshot, PlanVariance,
    # resource core (Phase 2)
    Resource, Team, TeamMember, Skill, ResourceSkill, ResourceRate,
    ResourceAvailability, ResourceShift,
    CapacityPlan, CapacityBucket, ResourceUtilisationFact, ResourceConflict,
    ResourceRecommendation,
    # budget (Phase 3)
    ProjectBudget, BudgetVersion, BudgetCategory, BudgetLine, BudgetCostCenterAllocation,
    BudgetActualLink, BudgetVariance, CashflowPlan, CashflowBucket, RollingForecast,
    # schedule forecast (Phase 4)
    ScheduleAnalysis, TaskScheduleResult, TaskEstimate, BurnSeries, MilestonePrediction, DelayEvent,
    SimulationRun,
    # risk management (Phase 5)
    RiskMatrixConfig, RiskCategory, Risk, RiskResponse, RiskEscalation,
    Issue, Assumption, Constraint, PlanningDependency, RootCauseAnalysis, LessonLearned,
    Stakeholder, Comment, Mention, Notification,
    CommunicationPlan, CommunicationActivity,
    Meeting, MeetingAttendee, MeetingActionItem, DecisionLog,
    DocumentReview, DocumentSignature, StakeholderEscalation,
    # quality planning (Phase 7)
    QualityStandard, QualityPlan, AcceptanceCriterion, Defect,
    InspectionPlan, InspectionItem, TestPlan, TestCase, Inspection,
    Checklist, ChecklistItem, ChecklistRun, ChecklistResult,
    NonConformanceReport, CorrectivePreventiveAction, AuditFinding, QualityKPISnapshot,
    # dashboard engine (Phase 8)
    DashboardKPISnapshot, KPIThresholdConfig, DashboardDefinition, DashboardWidget,
    # reporting engine (Phase 9)
    ReportDefinition, ReportSchedule, ReportSnapshot, ReportExportLog,
    # AI forecast engine (Phase 10)
    FeatureSet, FeatureVector, ForecastModelRegistry, Prediction,
    Insight, PredictionAccuracy, AIAlertRule,
    # construction contract, site execution & WIP (Phase 11)
    ConstructionAccountingConfig, WIPEntry, WIPBalance, WIPReliefDocument, WIPReliefLine,
    Contract, ContractMilestone, VariationOrder, VariationOrderLine, WorkMeasurement,
    SubcontractPackage, SubcontractBOQLine, WorkOrder, MaterialIssueToSubcontractor,
    RetentionLedger, AdvancePayment, AdvanceRecoverySchedule, PriceEscalation,
    InterimPaymentCertificate, BillingMeasurement, RevenueRecognitionRun, SubcontractorRABill,
    MaterialReconciliation, EquipmentLog, DailyProgressReport, DPRLine, ProductivityNorm,
)


# ============================================================ Calendars
class CalendarWorkdayInline(admin.TabularInline):
    model = CalendarWorkday
    extra = 0


class CalendarHolidayInline(admin.TabularInline):
    model = CalendarHoliday
    extra = 0


class CalendarShiftInline(admin.TabularInline):
    model = CalendarShift
    extra = 0


@admin.register(Calendar)
class CalendarAdmin(admin.ModelAdmin):
    list_display = ['name', 'calendar_type', 'company', 'is_default', 'timezone', 'created_at']
    list_filter = ['calendar_type', 'is_default']
    search_fields = ['name', 'company__company_name']
    raw_id_fields = ['company', 'created_by']
    inlines = [CalendarWorkdayInline, CalendarHolidayInline, CalendarShiftInline]


@admin.register(CalendarHoliday)
class CalendarHolidayAdmin(admin.ModelAdmin):
    list_display = ['name', 'date', 'calendar', 'is_working_override', 'recurring']
    list_filter = ['is_working_override', 'recurring']
    search_fields = ['name', 'calendar__name']
    raw_id_fields = ['calendar']
    date_hierarchy = 'date'


# ============================================================ Project Definition
@admin.register(Portfolio)
class PortfolioAdmin(admin.ModelAdmin):
    list_display = ['name', 'code', 'company', 'status', 'start_date', 'end_date']
    list_filter = ['status']
    search_fields = ['name', 'code', 'company__company_name']
    raw_id_fields = ['company', 'owner', 'created_by']


@admin.register(Program)
class ProgramAdmin(admin.ModelAdmin):
    list_display = ['name', 'code', 'company', 'portfolio', 'status']
    list_filter = ['status']
    search_fields = ['name', 'code']
    raw_id_fields = ['company', 'portfolio', 'manager', 'created_by']


@admin.register(ProgramProject)
class ProgramProjectAdmin(admin.ModelAdmin):
    list_display = ['program', 'project', 'sort_order', 'created_at']
    search_fields = ['program__name', 'project__project_name']
    raw_id_fields = ['program', 'project']


@admin.register(BusinessUnit)
class BusinessUnitAdmin(admin.ModelAdmin):
    list_display = ['name', 'code', 'company', 'head', 'is_active']
    list_filter = ['is_active']
    search_fields = ['name', 'code']
    raw_id_fields = ['company', 'head']


@admin.register(ProjectCategory)
class ProjectCategoryAdmin(admin.ModelAdmin):
    list_display = ['name', 'code', 'company', 'parent_category', 'is_active']
    list_filter = ['is_active']
    search_fields = ['name', 'code']
    raw_id_fields = ['company', 'parent_category']


@admin.register(StrategicGoal)
class StrategicGoalAdmin(admin.ModelAdmin):
    list_display = ['title', 'company', 'portfolio', 'status', 'target_date']
    list_filter = ['status']
    search_fields = ['title']
    raw_id_fields = ['company', 'portfolio', 'created_by']


@admin.register(ProjectStrategicAlignment)
class ProjectStrategicAlignmentAdmin(admin.ModelAdmin):
    list_display = ['project', 'strategic_goal', 'contribution_weight']
    search_fields = ['project__project_name', 'strategic_goal__title']
    raw_id_fields = ['project', 'strategic_goal']


@admin.register(ProjectPlanningProfile)
class ProjectPlanningProfileAdmin(admin.ModelAdmin):
    list_display = ['project', 'program', 'category', 'business_unit', 'priority', 'health']
    list_filter = ['priority', 'health']
    search_fields = ['project__project_name']
    raw_id_fields = ['project', 'program', 'category', 'business_unit', 'created_by']


class PlanningTemplateItemInline(admin.TabularInline):
    model = PlanningTemplateItem
    extra = 0
    raw_id_fields = ['parent_item']


@admin.register(PlanningTemplate)
class PlanningTemplateAdmin(admin.ModelAdmin):
    list_display = ['name', 'template_type', 'company', 'is_active', 'created_at']
    list_filter = ['template_type', 'is_active']
    search_fields = ['name']
    raw_id_fields = ['company', 'category', 'created_by']
    inlines = [PlanningTemplateItemInline]


# ============================================================ Scope
class DeliverableInline(admin.TabularInline):
    model = Deliverable
    extra = 0
    raw_id_fields = ['project', 'owner', 'created_by']
    show_change_link = True


class ScopeItemInline(admin.TabularInline):
    model = ScopeItem
    extra = 0
    raw_id_fields = ['deliverable', 'parent_item', 'project_work']
    show_change_link = True


@admin.register(ScopeBaseline)
class ScopeBaselineAdmin(admin.ModelAdmin):
    list_display = ['title', 'project', 'version_no', 'status', 'is_current', 'frozen_at']
    list_filter = ['status', 'is_current']
    search_fields = ['title', 'project__project_name']
    raw_id_fields = ['project', 'parent_version', 'frozen_by', 'approved_by', 'created_by']
    inlines = [DeliverableInline, ScopeItemInline]


@admin.register(Deliverable)
class DeliverableAdmin(admin.ModelAdmin):
    list_display = ['name', 'code', 'scope_baseline', 'deliverable_type', 'status', 'due_date']
    list_filter = ['deliverable_type', 'status']
    search_fields = ['name', 'code']
    raw_id_fields = ['scope_baseline', 'project', 'owner', 'created_by']


@admin.register(ScopeItem)
class ScopeItemAdmin(admin.ModelAdmin):
    list_display = ['name', 'code', 'scope_baseline', 'inclusion', 'deliverable']
    list_filter = ['inclusion']
    search_fields = ['name', 'code']
    raw_id_fields = ['scope_baseline', 'deliverable', 'parent_item', 'project_work']


class ScopeChangeLineInline(admin.TabularInline):
    model = ScopeChangeLine
    extra = 0
    raw_id_fields = ['target_scope_item']


@admin.register(ScopeChangeRequest)
class ScopeChangeRequestAdmin(admin.ModelAdmin):
    list_display = ['cr_number', 'project', 'scope_baseline', 'change_type', 'status', 'created_at']
    list_filter = ['change_type', 'status']
    search_fields = ['cr_number', 'title', 'project__project_name']
    raw_id_fields = ['project', 'scope_baseline', 'requested_by', 'decided_by', 'resulting_baseline']
    inlines = [ScopeChangeLineInline]


# ============================================================ Schedule & WBS
class ScheduleTaskInline(admin.TabularInline):
    model = ScheduleTask
    extra = 0
    fields = ['wbs_code', 'task_name', 'task_type', 'planned_start', 'planned_end', 'progress_percentage', 'status']
    raw_id_fields = ['parent_task', 'project_work', 'calendar', 'responsible']
    show_change_link = True


@admin.register(ProjectSchedule)
class ProjectScheduleAdmin(admin.ModelAdmin):
    list_display = ['title', 'project', 'version', 'status', 'baseline_type', 'is_locked', 'calendar']
    list_filter = ['status', 'baseline_type', 'is_locked']
    search_fields = ['title', 'project__project_name']
    raw_id_fields = ['project', 'program', 'calendar', 'parent_revision', 'frozen_by', 'baseline_by', 'created_by']
    inlines = [ScheduleTaskInline]


@admin.register(ScheduleTask)
class ScheduleTaskAdmin(admin.ModelAdmin):
    list_display = ['wbs_code', 'task_name', 'schedule', 'task_type', 'planned_start', 'planned_end', 'progress_percentage', 'status', 'is_critical_path']
    list_filter = ['task_type', 'status', 'is_milestone', 'is_critical_path']
    search_fields = ['task_name', 'wbs_code', 'schedule__title']
    raw_id_fields = ['schedule', 'parent_task', 'project_work', 'calendar', 'responsible']


@admin.register(TaskDependency)
class TaskDependencyAdmin(admin.ModelAdmin):
    list_display = ['predecessor', 'successor', 'dependency_type', 'lag_days']
    list_filter = ['dependency_type']
    raw_id_fields = ['predecessor', 'successor']


@admin.register(ResourceAssignment)
class ResourceAssignmentAdmin(admin.ModelAdmin):
    list_display = ['resource', 'employee', 'task', 'role', 'allocation_percentage', 'booking_type', 'status', 'planned_cost']
    list_filter = ['role', 'booking_type', 'status']
    search_fields = ['resource__name', 'employee__employee_full_name', 'task__task_name']
    raw_id_fields = ['task', 'resource', 'employee']


@admin.register(Milestone)
class MilestoneAdmin(admin.ModelAdmin):
    list_display = ['name', 'schedule', 'milestone_type', 'status', 'target_date', 'is_contractual', 'requires_sign_off']
    list_filter = ['milestone_type', 'status', 'is_contractual', 'requires_sign_off']
    search_fields = ['name', 'schedule__title']
    raw_id_fields = ['schedule', 'task', 'approved_by']
    date_hierarchy = 'target_date'


@admin.register(TaskProgressLog)
class TaskProgressLogAdmin(admin.ModelAdmin):
    list_display = ['task', 'log_date', 'progress_percentage', 'logged_by']
    search_fields = ['task__task_name']
    raw_id_fields = ['task', 'logged_by']
    date_hierarchy = 'log_date'


@admin.register(ForecastSnapshot)
class ForecastSnapshotAdmin(admin.ModelAdmin):
    list_display = ['schedule', 'snapshot_date', 'method', 'schedule_performance_index', 'cost_performance_index',
                    'schedule_variance_days', 'estimate_at_completion', 'vac', 'confidence']
    list_filter = ['method']
    search_fields = ['schedule__title']
    raw_id_fields = ['schedule', 'created_by']
    date_hierarchy = 'snapshot_date'


@admin.register(TaskBaselineSnapshot)
class TaskBaselineSnapshotAdmin(admin.ModelAdmin):
    list_display = ['task', 'schedule', 'baseline_type', 'baseline_start', 'baseline_end', 'captured_at']
    list_filter = ['baseline_type']
    search_fields = ['task__task_name', 'schedule__title']
    raw_id_fields = ['schedule', 'task']


@admin.register(PlanVariance)
class PlanVarianceAdmin(admin.ModelAdmin):
    list_display = ['schedule', 'task', 'as_of_date', 'finish_variance_days', 'duration_variance_days', 'progress_variance']
    search_fields = ['schedule__title', 'task__task_name']
    raw_id_fields = ['schedule', 'task']
    date_hierarchy = 'as_of_date'


# ============================================================ Resource Planning (Phase 2)
class TeamMemberInline(admin.TabularInline):
    model = TeamMember
    extra = 0
    raw_id_fields = ['resource']
    show_change_link = True


class ResourceSkillInline(admin.TabularInline):
    model = ResourceSkill
    extra = 0
    raw_id_fields = ['skill']


class ResourceRateInline(admin.TabularInline):
    model = ResourceRate
    extra = 0


@admin.register(Resource)
class ResourceAdmin(admin.ModelAdmin):
    list_display = ['name', 'code', 'resource_type', 'company', 'reference_source', 'status', 'capacity_per_day']
    list_filter = ['resource_type', 'status', 'reference_source', 'is_consumable']
    search_fields = ['name', 'code', 'reference_id']
    raw_id_fields = ['company', 'employee', 'unit_of_measure', 'default_calendar']
    inlines = [ResourceSkillInline, ResourceRateInline]


@admin.register(Team)
class TeamAdmin(admin.ModelAdmin):
    list_display = ['name', 'code', 'company', 'lead', 'is_active']
    list_filter = ['is_active']
    search_fields = ['name', 'code']
    raw_id_fields = ['company', 'lead']
    inlines = [TeamMemberInline]


@admin.register(TeamMember)
class TeamMemberAdmin(admin.ModelAdmin):
    list_display = ['team', 'resource', 'role_in_team', 'allocation_default', 'active_from', 'active_to']
    search_fields = ['team__name', 'resource__name']
    raw_id_fields = ['team', 'resource']


@admin.register(Skill)
class SkillAdmin(admin.ModelAdmin):
    list_display = ['name', 'code', 'category', 'company', 'is_active']
    list_filter = ['is_active', 'category']
    search_fields = ['name', 'code']
    raw_id_fields = ['company']


@admin.register(ResourceSkill)
class ResourceSkillAdmin(admin.ModelAdmin):
    list_display = ['resource', 'skill', 'proficiency', 'proficiency_score', 'certified', 'source']
    list_filter = ['proficiency', 'certified', 'source']
    search_fields = ['resource__name', 'skill__name']
    raw_id_fields = ['resource', 'skill']


@admin.register(ResourceRate)
class ResourceRateAdmin(admin.ModelAdmin):
    list_display = ['resource', 'rate_type', 'hourly_rate', 'daily_rate', 'currency', 'cost_basis', 'effective_from', 'effective_to', 'source']
    list_filter = ['rate_type', 'cost_basis', 'source', 'currency']
    search_fields = ['resource__name']
    raw_id_fields = ['resource']
    date_hierarchy = 'effective_from'


@admin.register(ResourceAvailability)
class ResourceAvailabilityAdmin(admin.ModelAdmin):
    list_display = ['resource', 'date', 'available_hours', 'reason', 'source']
    list_filter = ['reason', 'source']
    search_fields = ['resource__name']
    raw_id_fields = ['resource']
    date_hierarchy = 'date'


@admin.register(ResourceShift)
class ResourceShiftAdmin(admin.ModelAdmin):
    list_display = ['resource', 'date', 'shift', 'hrm_shift_ref']
    search_fields = ['resource__name', 'shift__shift_name']
    raw_id_fields = ['resource', 'shift']
    date_hierarchy = 'date'


class CapacityBucketInline(admin.TabularInline):
    model = CapacityBucket
    extra = 0
    raw_id_fields = ['resource']


@admin.register(CapacityPlan)
class CapacityPlanAdmin(admin.ModelAdmin):
    list_display = ['scope', 'scope_ref', 'period', 'company', 'start_date', 'end_date']
    list_filter = ['scope', 'period']
    raw_id_fields = ['company']
    inlines = [CapacityBucketInline]


@admin.register(ResourceUtilisationFact)
class ResourceUtilisationFactAdmin(admin.ModelAdmin):
    list_display = ['resource', 'period_date', 'available_hours', 'allocated_hours', 'utilisation_pct', 'bench_hours']
    search_fields = ['resource__name']
    raw_id_fields = ['resource']
    date_hierarchy = 'period_date'


@admin.register(ResourceConflict)
class ResourceConflictAdmin(admin.ModelAdmin):
    list_display = ['resource', 'conflict_type', 'severity', 'status', 'period_start', 'period_end', 'detected_at']
    list_filter = ['conflict_type', 'severity', 'status']
    search_fields = ['resource__name']
    raw_id_fields = ['resource', 'resolved_by']
    date_hierarchy = 'detected_at'


@admin.register(ResourceRecommendation)
class ResourceRecommendationAdmin(admin.ModelAdmin):
    list_display = ['recommended_resource', 'task', 'recommendation_type', 'score', 'status', 'generated_by', 'created_at']
    list_filter = ['recommendation_type', 'status', 'generated_by']
    search_fields = ['recommended_resource__name', 'task__task_name']
    raw_id_fields = ['recommended_resource', 'task', 'required_skill']


# ============================================================ Budget (Phase 3)
class BudgetLineInline(admin.TabularInline):
    model = BudgetLine
    extra = 0
    raw_id_fields = ['category', 'schedule_task', 'scope_item', 'cost_center', 'profit_center',
                     'gl_account', 'boq_budget_line', 'unit', 'currency', 'tax_code']


class BudgetCostCenterAllocationInline(admin.TabularInline):
    model = BudgetCostCenterAllocation
    extra = 0
    raw_id_fields = ['cost_center', 'profit_center']


class BudgetVersionInline(admin.TabularInline):
    model = BudgetVersion
    extra = 0
    raw_id_fields = ['parent_version', 'frozen_by', 'approved_by', 'created_by']
    show_change_link = True


@admin.register(ProjectBudget)
class ProjectBudgetAdmin(admin.ModelAdmin):
    list_display = ['title', 'code', 'project', 'company', 'budget_class', 'status', 'base_currency', 'created_at']
    list_filter = ['budget_class', 'status']
    search_fields = ['title', 'code', 'project__project_name']
    raw_id_fields = ['project', 'company', 'base_currency', 'linked_schedule', 'created_by']
    inlines = [BudgetVersionInline]


@admin.register(BudgetVersion)
class BudgetVersionAdmin(admin.ModelAdmin):
    list_display = ['budget', 'version_no', 'version_type', 'status', 'is_current', 'is_baseline', 'total_planned_cost', 'created_at']
    list_filter = ['version_type', 'status', 'is_current', 'is_baseline']
    search_fields = ['budget__title']
    raw_id_fields = ['budget', 'parent_version', 'frozen_by', 'approved_by', 'created_by']
    inlines = [BudgetLineInline, BudgetCostCenterAllocationInline]


@admin.register(BudgetCategory)
class BudgetCategoryAdmin(admin.ModelAdmin):
    list_display = ['code', 'name', 'cost_nature', 'company', 'parent', 'is_active']
    list_filter = ['cost_nature', 'is_active']
    search_fields = ['code', 'name']
    raw_id_fields = ['company', 'parent', 'default_gl_account']


@admin.register(BudgetLine)
class BudgetLineAdmin(admin.ModelAdmin):
    list_display = ['version', 'cost_type', 'cost_nature', 'description', 'quantity', 'unit_rate', 'planned_amount_base']
    list_filter = ['cost_type', 'cost_nature']
    search_fields = ['description', 'version__budget__title']
    raw_id_fields = ['version', 'category', 'schedule_task', 'scope_item', 'cost_center', 'profit_center',
                     'gl_account', 'boq_budget_line', 'unit', 'currency', 'tax_code']


@admin.register(BudgetCostCenterAllocation)
class BudgetCostCenterAllocationAdmin(admin.ModelAdmin):
    list_display = ['version', 'cost_center', 'profit_center', 'department_ref', 'allocation_pct', 'amount_base']
    search_fields = ['version__budget__title']
    raw_id_fields = ['version', 'cost_center', 'profit_center']


@admin.register(BudgetActualLink)
class BudgetActualLinkAdmin(admin.ModelAdmin):
    list_display = ['budget_line', 'actual_source', 'actual_reference_id', 'actual_amount_base', 'actual_date', 'synced_at']
    list_filter = ['actual_source']
    search_fields = ['actual_reference_id']
    raw_id_fields = ['budget_line']
    date_hierarchy = 'actual_date'


@admin.register(BudgetVariance)
class BudgetVarianceAdmin(admin.ModelAdmin):
    list_display = ['version', 'cost_type', 'cost_center', 'as_of_date', 'planned_base', 'committed_base', 'actual_base', 'variance_base']
    list_filter = ['cost_type']
    search_fields = ['version__budget__title']
    raw_id_fields = ['version', 'cost_center']
    date_hierarchy = 'as_of_date'


class CashflowBucketInline(admin.TabularInline):
    model = CashflowBucket
    extra = 0


@admin.register(CashflowPlan)
class CashflowPlanAdmin(admin.ModelAdmin):
    list_display = ['budget', 'version', 'period', 'start_date', 'end_date', 'pushed_to_forecast', 'created_at']
    list_filter = ['period', 'pushed_to_forecast']
    search_fields = ['budget__title']
    raw_id_fields = ['budget', 'version', 'currency', 'created_by']
    inlines = [CashflowBucketInline]


@admin.register(RollingForecast)
class RollingForecastAdmin(admin.ModelAdmin):
    list_display = ['budget', 'version', 'as_of_date', 'method', 'bac_base', 'actual_base', 'cpi', 'etc_base', 'eac_base']
    list_filter = ['method']
    search_fields = ['budget__title']
    raw_id_fields = ['budget', 'version', 'created_by']
    date_hierarchy = 'as_of_date'


# ============================================================ Schedule Forecast (Phase 4)
class TaskScheduleResultInline(admin.TabularInline):
    model = TaskScheduleResult
    extra = 0
    raw_id_fields = ['task']
    readonly_fields = ['task', 'early_start', 'early_finish', 'late_start', 'late_finish',
                       'total_float_days', 'free_float_days', 'is_critical',
                       'pert_expected_duration', 'pert_variance', 'schedule_variance_days', 'predicted_finish']


@admin.register(ScheduleAnalysis)
class ScheduleAnalysisAdmin(admin.ModelAdmin):
    list_display = ['schedule', 'as_of_date', 'method', 'project_finish_date',
                    'critical_path_length_days', 'total_float_min', 'status', 'computed_at']
    list_filter = ['method', 'status']
    search_fields = ['schedule__title']
    raw_id_fields = ['schedule', 'computed_by']
    date_hierarchy = 'as_of_date'
    inlines = [TaskScheduleResultInline]


@admin.register(TaskScheduleResult)
class TaskScheduleResultAdmin(admin.ModelAdmin):
    list_display = ['analysis', 'task', 'early_start', 'early_finish', 'total_float_days', 'is_critical', 'predicted_finish']
    list_filter = ['is_critical']
    search_fields = ['task__task_name']
    raw_id_fields = ['analysis', 'task']


@admin.register(TaskEstimate)
class TaskEstimateAdmin(admin.ModelAdmin):
    list_display = ['task', 'optimistic_days', 'most_likely_days', 'pessimistic_days', 'updated_at']
    search_fields = ['task__task_name']
    raw_id_fields = ['task']


@admin.register(BurnSeries)
class BurnSeriesAdmin(admin.ModelAdmin):
    list_display = ['schedule', 'series_type', 'as_of_date', 'planned_value', 'actual_value', 'remaining', 'velocity']
    list_filter = ['series_type']
    search_fields = ['schedule__title']
    raw_id_fields = ['schedule']
    date_hierarchy = 'as_of_date'


@admin.register(MilestonePrediction)
class MilestonePredictionAdmin(admin.ModelAdmin):
    list_display = ['milestone', 'analysis', 'target_date', 'predicted_date', 'slip_days', 'risk_level', 'confidence']
    list_filter = ['risk_level']
    search_fields = ['milestone__name']
    raw_id_fields = ['analysis', 'milestone']


@admin.register(DelayEvent)
class DelayEventAdmin(admin.ModelAdmin):
    list_display = ['schedule', 'task', 'delay_type', 'start_date', 'expected_days', 'actual_days',
                    'impact_on_critical', 'status']
    list_filter = ['delay_type', 'status', 'impact_on_critical']
    search_fields = ['schedule__title', 'description', 'source_reference']
    raw_id_fields = ['schedule', 'task', 'created_by']
    date_hierarchy = 'start_date'


@admin.register(SimulationRun)
class SimulationRunAdmin(admin.ModelAdmin):
    list_display = ['schedule', 'method', 'iterations', 'status', 'p50_finish', 'p80_finish',
                    'mean_finish', 'std_dev_days', 'run_at']
    list_filter = ['method', 'status']
    search_fields = ['schedule__title']
    raw_id_fields = ['schedule', 'run_by']
    readonly_fields = ['p10_finish', 'p50_finish', 'p80_finish', 'p90_finish', 'mean_finish',
                       'std_dev_days', 'critical_index', 'error_message', 'run_at', 'completed_at']
    date_hierarchy = 'run_at'


# ============================================================ Risk Management (Phase 5)
@admin.register(RiskMatrixConfig)
class RiskMatrixConfigAdmin(admin.ModelAdmin):
    list_display = ['name', 'company', 'scoring', 'is_default',
                    'threshold_low', 'threshold_medium', 'threshold_high', 'threshold_critical']
    list_filter = ['scoring', 'is_default']
    search_fields = ['name']
    raw_id_fields = ['company', 'created_by']


@admin.register(RiskCategory)
class RiskCategoryAdmin(admin.ModelAdmin):
    list_display = ['name', 'code', 'company', 'parent', 'is_active']
    list_filter = ['is_active']
    search_fields = ['name', 'code']
    raw_id_fields = ['company', 'parent']


class RiskResponseInline(admin.TabularInline):
    model = RiskResponse
    extra = 0
    raw_id_fields = ['owner', 'created_by']


@admin.register(Risk)
class RiskAdmin(admin.ModelAdmin):
    list_display = ['risk_ref', 'title', 'level', 'risk_type', 'status', 'priority',
                    'probability_level', 'impact_level', 'inherent_score', 'residual_score', 'owner']
    list_filter = ['level', 'risk_type', 'status', 'priority', 'response_strategy']
    search_fields = ['risk_ref', 'title', 'description']
    raw_id_fields = ['company', 'portfolio', 'program', 'project', 'task', 'category',
                     'owner', 'identified_by', 'created_by']
    readonly_fields = ['inherent_score', 'residual_score', 'priority']
    inlines = [RiskResponseInline]
    date_hierarchy = 'created_at'


@admin.register(RiskResponse)
class RiskResponseAdmin(admin.ModelAdmin):
    list_display = ['risk', 'response_kind', 'status', 'approval_status', 'owner', 'due_date',
                    'cost_estimate', 'effectiveness']
    list_filter = ['response_kind', 'status', 'approval_status', 'effectiveness']
    search_fields = ['risk__risk_ref', 'action_description']
    raw_id_fields = ['risk', 'owner', 'created_by']


@admin.register(RiskEscalation)
class RiskEscalationAdmin(admin.ModelAdmin):
    list_display = ['risk', 'issue', 'escalated_from', 'escalated_to', 'level_before', 'level_after',
                    'escalated_at', 'acknowledged_at']
    search_fields = ['risk__risk_ref', 'reason']
    raw_id_fields = ['risk', 'issue', 'escalated_from', 'escalated_to']
    date_hierarchy = 'escalated_at'


@admin.register(Issue)
class IssueAdmin(admin.ModelAdmin):
    list_display = ['issue_ref', 'title', 'level', 'severity', 'priority', 'status', 'source_risk', 'owner']
    list_filter = ['level', 'severity', 'priority', 'status']
    search_fields = ['issue_ref', 'title', 'description']
    raw_id_fields = ['company', 'portfolio', 'program', 'project', 'task', 'source_risk',
                     'owner', 'raised_by', 'created_by']
    date_hierarchy = 'created_at'


@admin.register(Assumption)
class AssumptionAdmin(admin.ModelAdmin):
    list_display = ['statement', 'level', 'validity', 'status', 'owner']
    list_filter = ['validity', 'status', 'level']
    search_fields = ['statement']
    raw_id_fields = ['company', 'portfolio', 'program', 'project', 'task', 'owner', 'created_by']


@admin.register(Constraint)
class ConstraintAdmin(admin.ModelAdmin):
    list_display = ['description', 'level', 'constraint_type', 'severity', 'status', 'owner']
    list_filter = ['constraint_type', 'severity', 'status', 'level']
    search_fields = ['description']
    raw_id_fields = ['company', 'portfolio', 'program', 'project', 'task', 'owner', 'created_by']


@admin.register(PlanningDependency)
class PlanningDependencyAdmin(admin.ModelAdmin):
    list_display = ['description', 'level', 'dependency_type', 'status', 'needed_by_date', 'owner']
    list_filter = ['dependency_type', 'status', 'level']
    search_fields = ['description', 'depends_on_ref']
    raw_id_fields = ['company', 'portfolio', 'program', 'project', 'task', 'owner', 'created_by']


@admin.register(RootCauseAnalysis)
class RootCauseAnalysisAdmin(admin.ModelAdmin):
    list_display = ['content_type', 'object_id', 'method', 'analyst', 'created_at']
    list_filter = ['method']
    search_fields = ['root_cause', 'corrective_action', 'object_id']
    raw_id_fields = ['company', 'content_type', 'analyst', 'created_by']
    date_hierarchy = 'created_at'


@admin.register(LessonLearned)
class LessonLearnedAdmin(admin.ModelAdmin):
    list_display = ['title', 'source_type', 'category', 'visibility', 'project', 'created_at']
    list_filter = ['source_type', 'visibility']
    search_fields = ['title', 'what_happened', 'recommendation']
    raw_id_fields = ['company', 'project', 'category', 'created_by']
    date_hierarchy = 'created_at'


# ============================================================ Stakeholder Management (Phase 6)
@admin.register(Stakeholder)
class StakeholderAdmin(admin.ModelAdmin):
    list_display = ['__str__', 'level', 'stakeholder_kind', 'role', 'influence', 'interest',
                    'quadrant', 'engagement_current', 'engagement_desired', 'project']
    list_filter = ['level', 'stakeholder_kind', 'role', 'influence', 'interest', 'quadrant', 'sentiment']
    search_fields = ['external_name', 'external_org', 'external_email', 'employee__employee_full_name']
    raw_id_fields = ['company', 'portfolio', 'program', 'project', 'employee', 'created_by']
    date_hierarchy = 'created_at'


@admin.register(Comment)
class CommentAdmin(admin.ModelAdmin):
    list_display = ['content_type', 'object_id', 'author', 'parent_comment', 'is_edited', 'created_at']
    list_filter = ['is_edited', 'content_type']
    search_fields = ['body', 'object_id']
    raw_id_fields = ['content_type', 'author', 'parent_comment']
    date_hierarchy = 'created_at'


@admin.register(Mention)
class MentionAdmin(admin.ModelAdmin):
    list_display = ['mentioned_employee', 'content_type', 'object_id', 'comment', 'is_read', 'created_at']
    list_filter = ['is_read', 'content_type']
    raw_id_fields = ['comment', 'content_type', 'mentioned_employee', 'created_by']
    date_hierarchy = 'created_at'


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ['recipient_employee', 'category', 'title', 'channel', 'status', 'sent_at', 'created_at']
    list_filter = ['category', 'channel', 'status']
    search_fields = ['title', 'body']
    raw_id_fields = ['recipient_employee', 'content_type']
    date_hierarchy = 'created_at'


class CommunicationActivityInline(admin.TabularInline):
    model = CommunicationActivity
    extra = 0
    raw_id_fields = ['owner', 'created_by']
    filter_horizontal = ['audience']


@admin.register(CommunicationPlan)
class CommunicationPlanAdmin(admin.ModelAdmin):
    list_display = ['name', 'level', 'project', 'owner', 'created_at']
    list_filter = ['level']
    search_fields = ['name', 'objective']
    raw_id_fields = ['company', 'portfolio', 'program', 'project', 'owner', 'created_by']
    date_hierarchy = 'created_at'
    inlines = [CommunicationActivityInline]


@admin.register(CommunicationActivity)
class CommunicationActivityAdmin(admin.ModelAdmin):
    list_display = ['title', 'plan', 'channel', 'frequency', 'status', 'next_due_date', 'owner']
    list_filter = ['channel', 'frequency', 'status']
    search_fields = ['title', 'plan__name']
    raw_id_fields = ['plan', 'owner', 'created_by']
    filter_horizontal = ['audience']
    date_hierarchy = 'next_due_date'


class MeetingAttendeeInline(admin.TabularInline):
    model = MeetingAttendee
    extra = 0
    raw_id_fields = ['stakeholder', 'employee']


class MeetingActionItemInline(admin.TabularInline):
    model = MeetingActionItem
    extra = 0
    raw_id_fields = ['owner', 'linked_risk', 'linked_issue']


@admin.register(Meeting)
class MeetingAdmin(admin.ModelAdmin):
    list_display = ['title', 'meeting_type', 'level', 'status', 'scheduled_at', 'project', 'organizer']
    list_filter = ['meeting_type', 'status', 'level']
    search_fields = ['title', 'agenda', 'minutes']
    raw_id_fields = ['company', 'portfolio', 'program', 'project', 'organizer', 'created_by']
    date_hierarchy = 'scheduled_at'
    inlines = [MeetingAttendeeInline, MeetingActionItemInline]


@admin.register(MeetingAttendee)
class MeetingAttendeeAdmin(admin.ModelAdmin):
    list_display = ['meeting', 'employee', 'stakeholder', 'attendance', 'role']
    list_filter = ['attendance']
    raw_id_fields = ['meeting', 'stakeholder', 'employee']


@admin.register(MeetingActionItem)
class MeetingActionItemAdmin(admin.ModelAdmin):
    list_display = ['description', 'meeting', 'owner', 'due_date', 'status', 'linked_risk', 'linked_issue']
    list_filter = ['status']
    search_fields = ['description']
    raw_id_fields = ['meeting', 'owner', 'linked_risk', 'linked_issue']
    date_hierarchy = 'due_date'


@admin.register(DecisionLog)
class DecisionLogAdmin(admin.ModelAdmin):
    list_display = ['decision_ref', 'title', 'decision_type', 'status', 'level', 'project',
                    'decided_by', 'decision_date']
    list_filter = ['decision_type', 'status', 'level']
    search_fields = ['decision_ref', 'title', 'description', 'rationale']
    raw_id_fields = ['company', 'portfolio', 'program', 'project', 'decided_by',
                     'linked_meeting', 'superseded_by', 'created_by']
    date_hierarchy = 'decision_date'


class DocumentSignatureInline(admin.TabularInline):
    model = DocumentSignature
    extra = 0
    raw_id_fields = ['signer']
    readonly_fields = ['signature_hash', 'signed_at', 'ip_address']


@admin.register(DocumentReview)
class DocumentReviewAdmin(admin.ModelAdmin):
    list_display = ['title', 'version', 'review_type', 'status', 'level', 'project',
                    'initiated_by', 'due_date']
    list_filter = ['review_type', 'status', 'level']
    search_fields = ['title', 'document_ref']
    raw_id_fields = ['company', 'portfolio', 'program', 'project', 'initiated_by', 'created_by']
    date_hierarchy = 'created_at'
    inlines = [DocumentSignatureInline]


@admin.register(DocumentSignature)
class DocumentSignatureAdmin(admin.ModelAdmin):
    list_display = ['review', 'signer', 'signature_status', 'signed_at', 'ip_address']
    list_filter = ['signature_status']
    search_fields = ['review__title', 'signature_hash']
    raw_id_fields = ['review', 'signer']
    readonly_fields = ['signature_hash', 'signed_at']


@admin.register(StakeholderEscalation)
class StakeholderEscalationAdmin(admin.ModelAdmin):
    list_display = ['__str__', 'severity', 'status', 'level', 'project', 'raised_by',
                    'escalated_to', 'resolved_at']
    list_filter = ['severity', 'status', 'level']
    search_fields = ['reason', 'resolution']
    raw_id_fields = ['company', 'portfolio', 'program', 'project', 'raised_by', 'escalated_to',
                     'linked_decision', 'linked_meeting', 'created_by']
    date_hierarchy = 'created_at'


# ============================================================ Quality Planning (Phase 7)
@admin.register(QualityStandard)
class QualityStandardAdmin(admin.ModelAdmin):
    list_display = ['name', 'code', 'standard_body', 'reference_no', 'is_active', 'company']
    list_filter = ['standard_body', 'is_active']
    search_fields = ['name', 'code', 'reference_no']
    raw_id_fields = ['company', 'created_by']


@admin.register(QualityPlan)
class QualityPlanAdmin(admin.ModelAdmin):
    list_display = ['title', 'status', 'level', 'project', 'program', 'owner', 'created_at']
    list_filter = ['status', 'level']
    search_fields = ['title', 'objective']
    raw_id_fields = ['company', 'portfolio', 'program', 'project', 'task', 'owner', 'created_by']
    filter_horizontal = ['standards']
    date_hierarchy = 'created_at'


@admin.register(AcceptanceCriterion)
class AcceptanceCriterionAdmin(admin.ModelAdmin):
    list_display = ['__str__', 'method', 'mandatory', 'status', 'quality_plan', 'verified_by', 'verified_at']
    list_filter = ['method', 'mandatory', 'status']
    search_fields = ['criterion', 'metric', 'object_id']
    raw_id_fields = ['quality_plan', 'content_type', 'unit', 'verified_by', 'created_by']
    date_hierarchy = 'created_at'


@admin.register(Defect)
class DefectAdmin(admin.ModelAdmin):
    list_display = ['defect_ref', 'title', 'severity', 'defect_type', 'status', 'found_in',
                    'assigned_to', 'due_date', 'company']
    list_filter = ['severity', 'defect_type', 'status', 'found_in']
    search_fields = ['defect_ref', 'title', 'description', 'object_id']
    raw_id_fields = ['company', 'content_type', 'reported_by', 'assigned_to', 'rca', 'created_by']
    date_hierarchy = 'created_at'


class InspectionItemInline(admin.TabularInline):
    model = InspectionItem
    extra = 0
    raw_id_fields = ['acceptance_criterion']


@admin.register(InspectionPlan)
class InspectionPlanAdmin(admin.ModelAdmin):
    list_display = ['title', 'inspection_type', 'frequency', 'standard', 'owner', 'company', 'created_at']
    list_filter = ['inspection_type']
    search_fields = ['title']
    raw_id_fields = ['company', 'quality_plan', 'content_type', 'standard', 'owner', 'created_by']
    inlines = [InspectionItemInline]
    date_hierarchy = 'created_at'


class TestCaseInline(admin.TabularInline):
    model = TestCase
    extra = 0
    raw_id_fields = ['acceptance_criterion']


@admin.register(TestPlan)
class TestPlanAdmin(admin.ModelAdmin):
    list_display = ['title', 'test_type', 'environment', 'owner', 'company', 'created_at']
    list_filter = ['test_type']
    search_fields = ['title']
    raw_id_fields = ['company', 'quality_plan', 'content_type', 'owner', 'created_by']
    inlines = [TestCaseInline]
    date_hierarchy = 'created_at'


@admin.register(Inspection)
class InspectionAdmin(admin.ModelAdmin):
    list_display = ['__str__', 'result', 'score', 'inspection_date', 'inspector', 'linked_qc_ref', 'company']
    list_filter = ['result']
    search_fields = ['remarks', 'linked_qc_ref', 'object_id']
    raw_id_fields = ['company', 'inspection_plan', 'content_type', 'inspector', 'created_by']
    date_hierarchy = 'inspection_date'


class ChecklistItemInline(admin.TabularInline):
    model = ChecklistItem
    extra = 0


@admin.register(Checklist)
class ChecklistAdmin(admin.ModelAdmin):
    list_display = ['name', 'checklist_kind', 'category', 'is_template', 'company', 'created_at']
    list_filter = ['checklist_kind', 'is_template']
    search_fields = ['name', 'category']
    raw_id_fields = ['company', 'created_by']
    inlines = [ChecklistItemInline]


class ChecklistResultInline(admin.TabularInline):
    model = ChecklistResult
    extra = 0
    raw_id_fields = ['item']


@admin.register(ChecklistRun)
class ChecklistRunAdmin(admin.ModelAdmin):
    list_display = ['__str__', 'checklist', 'result', 'score', 'run_by', 'run_at', 'company']
    list_filter = ['result']
    search_fields = ['notes', 'object_id']
    raw_id_fields = ['company', 'checklist', 'content_type', 'run_by']
    inlines = [ChecklistResultInline]
    date_hierarchy = 'run_at'


@admin.register(NonConformanceReport)
class NonConformanceReportAdmin(admin.ModelAdmin):
    list_display = ['ncr_ref', 'severity', 'disposition', 'status', 'raised_by',
                    'cost_of_nonconformance', 'company', 'created_at']
    list_filter = ['severity', 'disposition', 'status']
    search_fields = ['ncr_ref', 'description', 'object_id']
    raw_id_fields = ['company', 'content_type', 'standard', 'raised_by', 'rca', 'linked_defect',
                     'created_by', 'closed_by']
    date_hierarchy = 'created_at'


@admin.register(CorrectivePreventiveAction)
class CorrectivePreventiveActionAdmin(admin.ModelAdmin):
    list_display = ['capa_ref', 'action_kind', 'status', 'effectiveness_result', 'owner',
                    'due_date', 'company']
    list_filter = ['action_kind', 'status', 'effectiveness_result']
    search_fields = ['capa_ref', 'description', 'object_id']
    raw_id_fields = ['company', 'content_type', 'root_cause_ref', 'owner', 'verified_by', 'created_by']
    date_hierarchy = 'created_at'


@admin.register(AuditFinding)
class AuditFindingAdmin(admin.ModelAdmin):
    list_display = ['finding_ref', 'audit_title', 'finding_type', 'status', 'owner', 'linked_capa', 'company']
    list_filter = ['finding_type', 'status']
    search_fields = ['finding_ref', 'audit_title', 'finding', 'object_id']
    raw_id_fields = ['company', 'content_type', 'standard', 'owner', 'linked_capa', 'created_by']
    date_hierarchy = 'created_at'


@admin.register(QualityKPISnapshot)
class QualityKPISnapshotAdmin(admin.ModelAdmin):
    list_display = ['company', 'project', 'as_of_date', 'open_defects', 'critical_defects', 'ncr_count',
                    'ncr_closure_rate', 'first_pass_yield', 'inspection_pass_rate', 'computed_at']
    list_filter = ['as_of_date']
    raw_id_fields = ['company', 'project']
    date_hierarchy = 'as_of_date'


# ============================================================ Dashboard Engine (Phase 8)
@admin.register(DashboardKPISnapshot)
class DashboardKPISnapshotAdmin(admin.ModelAdmin):
    list_display = ['scope_level', 'scope_ref', 'company', 'as_of_date', 'health', 'computed_at']
    list_filter = ['scope_level', 'health', 'as_of_date']
    search_fields = ['scope_ref']
    raw_id_fields = ['company']
    date_hierarchy = 'as_of_date'


@admin.register(KPIThresholdConfig)
class KPIThresholdConfigAdmin(admin.ModelAdmin):
    list_display = ['metric_code', 'company', 'green_max', 'amber_max', 'direction',
                    'applies_to', 'is_default']
    list_filter = ['direction', 'applies_to', 'is_default']
    search_fields = ['metric_code', 'description']
    raw_id_fields = ['company', 'created_by']


class DashboardWidgetInline(admin.TabularInline):
    model = DashboardWidget
    extra = 0


@admin.register(DashboardDefinition)
class DashboardDefinitionAdmin(admin.ModelAdmin):
    list_display = ['name', 'audience', 'is_system', 'company', 'owner', 'created_at']
    list_filter = ['audience', 'is_system']
    search_fields = ['name']
    raw_id_fields = ['company', 'owner', 'created_by']
    inlines = [DashboardWidgetInline]


@admin.register(DashboardWidget)
class DashboardWidgetAdmin(admin.ModelAdmin):
    list_display = ['title', 'widget_code', 'viz_type', 'dashboard']
    list_filter = ['viz_type']
    search_fields = ['title', 'widget_code']
    raw_id_fields = ['dashboard']


# ============================================================ Reporting Engine (Phase 9)
@admin.register(ReportDefinition)
class ReportDefinitionAdmin(admin.ModelAdmin):
    list_display = ['code', 'title', 'category', 'is_active', 'is_scheduleable', 'data_service']
    list_filter = ['category', 'is_active', 'is_scheduleable']
    search_fields = ['code', 'title', 'description']
    raw_id_fields = ['created_by']


@admin.register(ReportSchedule)
class ReportScheduleAdmin(admin.ModelAdmin):
    list_display = ['name', 'report_definition', 'cron_expression', 'scope', 'company',
                    'is_active', 'last_run_at', 'next_run_at']
    list_filter = ['scope', 'delivery_format', 'is_active']
    search_fields = ['name', 'cron_expression']
    raw_id_fields = ['report_definition', 'company', 'periodic_task', 'created_by']


@admin.register(ReportSnapshot)
class ReportSnapshotAdmin(admin.ModelAdmin):
    list_display = ['report_definition', 'scope_ref', 'status', 'as_of_date', 'row_count',
                    'generated_by', 'generated_at']
    list_filter = ['status', 'triggered_by', 'as_of_date']
    search_fields = ['scope_ref']
    raw_id_fields = ['report_definition', 'company', 'generated_by']
    date_hierarchy = 'generated_at'


@admin.register(ReportExportLog)
class ReportExportLogAdmin(admin.ModelAdmin):
    list_display = ['report_snapshot', 'format', 'exported_by', 'exported_at', 'ip_address']
    list_filter = ['format', 'exported_at']
    raw_id_fields = ['report_snapshot', 'exported_by']


# ============================================================ AI Forecast Engine (Phase 10)
@admin.register(FeatureSet)
class FeatureSetAdmin(admin.ModelAdmin):
    list_display = ['code', 'name', 'target', 'scope_level', 'is_active', 'refresh_cron']
    list_filter = ['target', 'scope_level', 'is_active']
    search_fields = ['code', 'name']
    raw_id_fields = ['created_by']


@admin.register(FeatureVector)
class FeatureVectorAdmin(admin.ModelAdmin):
    list_display = ['feature_set', 'scope_ref', 'as_of_date', 'computed_at']
    list_filter = ['as_of_date']
    search_fields = ['scope_ref']
    raw_id_fields = ['feature_set']
    date_hierarchy = 'as_of_date'


@admin.register(ForecastModelRegistry)
class ForecastModelRegistryAdmin(admin.ModelAdmin):
    list_display = ['target', 'company', 'strategy_code', 'strategy_kind', 'version',
                    'is_active', 'activated_at']
    list_filter = ['target', 'strategy_kind', 'is_active']
    search_fields = ['strategy_code']
    raw_id_fields = ['company', 'activated_by']


@admin.register(Prediction)
class PredictionAdmin(admin.ModelAdmin):
    list_display = ['target', 'scope_level', 'scope_ref', 'confidence', 'as_of_date',
                    'status', 'created_at']
    list_filter = ['target', 'scope_level', 'status', 'as_of_date']
    search_fields = ['scope_ref']
    raw_id_fields = ['company', 'model_registry', 'inputs_ref']
    date_hierarchy = 'as_of_date'


@admin.register(Insight)
class InsightAdmin(admin.ModelAdmin):
    list_display = ['title', 'insight_type', 'category', 'severity', 'scope_ref',
                    'status', 'created_at']
    list_filter = ['insight_type', 'category', 'severity', 'status']
    search_fields = ['title', 'scope_ref']
    raw_id_fields = ['company', 'linked_prediction', 'generated_by', 'handled_by', 'content_type']


@admin.register(PredictionAccuracy)
class PredictionAccuracyAdmin(admin.ModelAdmin):
    list_display = ['target', 'scope_ref', 'model_registry', 'evaluated_at']
    list_filter = ['target', 'evaluated_at']
    search_fields = ['scope_ref']
    raw_id_fields = ['model_registry', 'prediction']


@admin.register(AIAlertRule)
class AIAlertRuleAdmin(admin.ModelAdmin):
    list_display = ['name', 'target', 'company', 'severity', 'channel', 'is_active']
    list_filter = ['target', 'severity', 'channel', 'is_active']
    search_fields = ['name']
    raw_id_fields = ['company', 'created_by']


# ============================================================ Construction (Phase 11)
@admin.register(ConstructionAccountingConfig)
class ConstructionAccountingConfigAdmin(admin.ModelAdmin):
    list_display = ['company', 'ar_account', 'revenue_account', 'wip_control_account', 'updated_at']
    search_fields = ['company__company_name']
    raw_id_fields = [
        'company', 'ar_account', 'revenue_account', 'retention_receivable_account',
        'advance_received_account', 'unbilled_receivable_account', 'deferred_revenue_account',
        'wip_control_account', 'cogs_account', 'retention_payable_account',
        'advance_recovery_account', 'ait_payable_account', 'vat_account',
        'ipc_journal', 'ra_bill_journal', 'revenue_recognition_journal',
    ]


@admin.register(WIPEntry)
class WIPEntryAdmin(admin.ModelAdmin):
    list_display = ('id', 'project', 'cost_center', 'item_category', 'direction',
                    'amount_base', 'status', 'entry_date')
    list_filter = ('direction', 'status', 'entry_date')
    search_fields = ('project__project_name', 'project__project_code', 'source_object_id')
    raw_id_fields = ('company', 'project', 'cost_center', 'item_category',
                     'source_content_type', 'journal_entry', 'created_by')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(WIPBalance)
class WIPBalanceAdmin(admin.ModelAdmin):
    list_display = ('id', 'project', 'cost_center', 'item_category',
                    'capitalized_base', 'relieved_base', 'outstanding_base')
    search_fields = ('project__project_name', 'project__project_code')
    raw_id_fields = ('company', 'project', 'cost_center', 'item_category')
    readonly_fields = ('created_at', 'updated_at')


class WIPReliefLineInline(admin.TabularInline):
    model = WIPReliefLine
    extra = 0
    raw_id_fields = ('cost_center', 'item_category')


@admin.register(WIPReliefDocument)
class WIPReliefDocumentAdmin(admin.ModelAdmin):
    list_display = ('relief_no', 'project', 'company', 'trigger', 'total_amount_base', 'status', 'relief_date')
    list_filter = ('status', 'trigger')
    search_fields = ('relief_no', 'project__project_name', 'project__project_code')
    raw_id_fields = ('company', 'project', 'contract', 'journal_entry', 'created_by')
    readonly_fields = ('created_at', 'updated_at', 'approved_at')
    inlines = [WIPReliefLineInline]


class SubcontractBOQLineInline(admin.TabularInline):
    model = SubcontractBOQLine
    extra = 0
    raw_id_fields = ('boq_line', 'unit')


@admin.register(SubcontractPackage)
class SubcontractPackageAdmin(admin.ModelAdmin):
    list_display = ('package_no', 'project', 'company', 'execution_mode', 'subcontractor',
                    'package_value', 'status', 'created_at')
    list_filter = ('status', 'execution_mode', 'is_back_to_back')
    search_fields = ('package_no', 'title')
    raw_id_fields = ('company', 'project', 'subcontractor', 'currency', 'created_by')
    readonly_fields = ('created_at', 'updated_at', 'awarded_at')
    inlines = [SubcontractBOQLineInline]


@admin.register(WorkOrder)
class WorkOrderAdmin(admin.ModelAdmin):
    list_display = ('wo_no', 'project', 'company', 'issued_to_type', 'package', 'value', 'status', 'created_at')
    list_filter = ('status', 'issued_to_type')
    search_fields = ('wo_no', 'scope_description')
    raw_id_fields = ('company', 'project', 'package', 'subcontractor', 'team', 'schedule_task',
                     'issued_by', 'created_by')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(MaterialIssueToSubcontractor)
class MaterialIssueToSubcontractorAdmin(admin.ModelAdmin):
    list_display = ('id', 'package', 'work_order', 'subcontractor', 'issue_value', 'recovered_value', 'issue_date')
    search_fields = ('material_issue_ref', 'item_ref')
    raw_id_fields = ('company', 'package', 'work_order', 'subcontractor')
    readonly_fields = ('created_at', 'updated_at')


class VariationOrderLineInline(admin.TabularInline):
    model = VariationOrderLine
    extra = 0
    raw_id_fields = ('boq_line',)


@admin.register(VariationOrder)
class VariationOrderAdmin(admin.ModelAdmin):
    list_display = ('vo_no', 'contract', 'company', 'vo_type', 'contract_value_impact', 'status', 'created_at')
    list_filter = ('status', 'vo_type')
    search_fields = ('vo_no', 'title', 'contract__contract_no')
    raw_id_fields = ('company', 'contract', 'project', 'scope_change_request',
                     'requested_by', 'decided_by', 'created_by')
    readonly_fields = ('created_at', 'updated_at', 'decided_at', 'revised_contract_value')
    inlines = [VariationOrderLineInline]


class ContractMilestoneInline(admin.TabularInline):
    model = ContractMilestone
    extra = 0
    raw_id_fields = ('milestone',)


@admin.register(Contract)
class ContractAdmin(admin.ModelAdmin):
    list_display = ('contract_no', 'title', 'project', 'company', 'contract_type',
                    'contract_value', 'status', 'created_at')
    list_filter = ('contract_type', 'status', 'has_escalation')
    search_fields = ('contract_no', 'title', 'client_name', 'project__project_code')
    raw_id_fields = ('project', 'company', 'currency', 'cost_center', 'approved_by', 'created_by')
    readonly_fields = ('created_at', 'updated_at', 'approved_at')
    inlines = [ContractMilestoneInline]


@admin.register(ContractMilestone)
class ContractMilestoneAdmin(admin.ModelAdmin):
    list_display = ('name', 'contract', 'trigger', 'milestone_value', 'target_date', 'status')
    list_filter = ('trigger', 'status')
    search_fields = ('name', 'contract__contract_no')
    raw_id_fields = ('contract', 'milestone')


@admin.register(WorkMeasurement)
class WorkMeasurementAdmin(admin.ModelAdmin):
    list_display = ('measurement_no', 'project', 'boq_line', 'current_qty', 'cumulative_qty',
                    'measured_value', 'status', 'is_joint_measurement')
    list_filter = ('status', 'is_joint_measurement')
    search_fields = ('measurement_no', 'project__project_code', 'boq_line__code')
    raw_id_fields = ('company', 'project', 'boq_line', 'schedule_task',
                     'measured_by', 'verified_by', 'created_by')
    readonly_fields = ('created_at', 'updated_at', 'verified_at')


@admin.register(RetentionLedger)
class RetentionLedgerAdmin(admin.ModelAdmin):
    list_display = ('contract', 'bill_type', 'bill_ref', 'held_amount', 'released_amount', 'balance')
    list_filter = ('bill_type', 'release_trigger')
    search_fields = ('bill_ref', 'contract__contract_no')
    raw_id_fields = ('contract',)


class AdvanceRecoveryInline(admin.TabularInline):
    model = AdvanceRecoverySchedule
    extra = 0


@admin.register(AdvancePayment)
class AdvancePaymentAdmin(admin.ModelAdmin):
    list_display = ('contract', 'advance_type', 'advance_amount', 'balance', 'status', 'paid_date')
    list_filter = ('advance_type', 'status')
    search_fields = ('contract__contract_no',)
    raw_id_fields = ('contract', 'created_by')
    inlines = [AdvanceRecoveryInline]


@admin.register(PriceEscalation)
class PriceEscalationAdmin(admin.ModelAdmin):
    list_display = ('contract', 'period_from', 'period_to', 'escalation_factor', 'escalation_amount')
    search_fields = ('contract__contract_no',)
    raw_id_fields = ('contract', 'computed_by', 'applied_to_ipc')


class BillingMeasurementInline(admin.TabularInline):
    model = BillingMeasurement
    extra = 0
    raw_id_fields = ('work_measurement',)


@admin.register(InterimPaymentCertificate)
class InterimPaymentCertificateAdmin(admin.ModelAdmin):
    list_display = ('ipc_no', 'contract', 'gross_work_value', 'net_certified_amount', 'status', 'certified_at')
    list_filter = ('status',)
    search_fields = ('ipc_no', 'contract__contract_no')
    raw_id_fields = ('company', 'contract', 'journal_entry', 'certified_by', 'created_by')
    readonly_fields = ('created_at', 'updated_at', 'certified_at')
    inlines = [BillingMeasurementInline]


@admin.register(BillingMeasurement)
class BillingMeasurementAdmin(admin.ModelAdmin):
    list_display = ('id', 'work_measurement', 'ipc', 'billed_qty', 'billed_value')
    search_fields = ('work_measurement__measurement_no', 'ipc__ipc_no')
    raw_id_fields = ('work_measurement', 'ipc')


@admin.register(SubcontractorRABill)
class SubcontractorRABillAdmin(admin.ModelAdmin):
    list_display = ('ra_no', 'package', 'company', 'subcontractor', 'gross_work_value',
                    'net_payable_amount', 'status', 'created_at')
    list_filter = ('status',)
    search_fields = ('ra_no', 'package__package_no')
    raw_id_fields = ('company', 'package', 'work_order', 'subcontractor', 'payment', 'journal_entry',
                     'certified_by', 'created_by')
    readonly_fields = ('created_at', 'updated_at', 'certified_at', 'ap_payable_ref', 'payment_ref')


@admin.register(RevenueRecognitionRun)
class RevenueRecognitionRunAdmin(admin.ModelAdmin):
    list_display = ('run_no', 'contract', 'company', 'method', 'percent_complete',
                    'period_revenue', 'period_cost', 'status', 'as_of_date')
    list_filter = ('status', 'method')
    search_fields = ('run_no', 'contract__contract_no')
    raw_id_fields = ('company', 'contract', 'project', 'journal_entry', 'wip_relief', 'created_by')
    readonly_fields = ('created_at', 'updated_at', 'posted_at')


@admin.register(MaterialReconciliation)
class MaterialReconciliationAdmin(admin.ModelAdmin):
    list_display = ('id', 'project', 'company', 'item_ref', 'issued_qty', 'consumed_qty',
                    'wastage_qty', 'wastage_pct', 'created_at')
    search_fields = ('item_ref',)
    raw_id_fields = ('company', 'project', 'boq_line', 'reconciled_by')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(EquipmentLog)
class EquipmentLogAdmin(admin.ModelAdmin):
    list_display = ('id', 'project', 'company', 'resource', 'log_date', 'working_hours',
                    'idle_hours', 'breakdown_hours')
    list_filter = ('log_date',)
    raw_id_fields = ('company', 'project', 'resource')
    readonly_fields = ('created_at', 'updated_at')


class DPRLineInline(admin.TabularInline):
    model = DPRLine
    extra = 0
    raw_id_fields = ('boq_line',)


@admin.register(DailyProgressReport)
class DailyProgressReportAdmin(admin.ModelAdmin):
    list_display = ('id', 'project', 'company', 'report_date', 'location_ref', 'weather',
                    'weather_lost_hours', 'status')
    list_filter = ('status', 'weather')
    raw_id_fields = ('company', 'project', 'prepared_by')
    readonly_fields = ('created_at', 'updated_at', 'delay_event_ref')
    inlines = [DPRLineInline]


@admin.register(ProductivityNorm)
class ProductivityNormAdmin(admin.ModelAdmin):
    list_display = ('id', 'company', 'crew_definition', 'expected_output_per_day', 'unit', 'is_active')
    list_filter = ('is_active',)
    search_fields = ('crew_definition',)
    raw_id_fields = ('company', 'work_breakdown', 'boq_line', 'unit')
    readonly_fields = ('created_at', 'updated_at')
