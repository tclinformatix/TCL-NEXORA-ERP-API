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
    list_display = ['employee', 'task', 'role', 'allocation_percentage']
    list_filter = ['role']
    search_fields = ['employee__employee_full_name', 'task__task_name']
    raw_id_fields = ['task', 'employee']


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
    list_display = ['schedule', 'snapshot_date', 'schedule_performance_index', 'cost_performance_index', 'estimate_at_completion']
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
