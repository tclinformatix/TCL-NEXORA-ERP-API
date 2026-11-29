from datetime import datetime
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils.timezone import now

from snapshot.models import CompanyModelSnapShot
from audit.mixins import AuditLogMixin
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.system_manager_utils import SystemManager

from project_management.models import Project
from ..models import ProjectSchedule, ScheduleTask, TaskDependency, Milestone, TaskBaselineSnapshot, PlanVariance,Calendar,Program
from ..common import build_object_history
from ..engine_core.scheduling.baseline import baseline_fields_for_task, snapshot_values_for_task, compute_task_variance
from ..engine_core.scheduling.wbs import wbs_sort_key
from ..serializers.project_schedule_serializer import (
    ProjectScheduleListSerializer, ProjectScheduleDetailSerializer,
    ProjectScheduleCreateSerializer, ProjectScheduleUpdateSerializer,
)
from ..serializers.wbs_serializer import (
    ScheduleTaskSerializer, TaskDependencySerializer, MilestoneSerializer, PlanVarianceSerializer,
)
from snapshot.serializers import CompanyModelSnapshotListSerializer

import logging
from ..common import assert_project_in_scope
logger = logging.getLogger(__name__)


class ProjectScheduleUtils:
    """Business logic for the planning-baseline container (ProjectSchedule)."""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company, self.user_companies = self.user_access_service_utils.get_user_company()
        self.user_locations = self.user_access_service_utils.get_user_location()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    # ---------------- helpers ----------------
    def _schedule_company(self, schedule):
        return getattr(getattr(schedule.project, 'project_type', None), 'company', None)

    def _get_schedule(self, schedule_id):
        schedule = (ProjectSchedule.objects
                    .select_related('project__project_type__company', 'calendar', 'program')
                    .filter(pk=schedule_id).first())
        if not schedule:
            raise ProjectSchedule.DoesNotExist(f"Schedule {schedule_id} not found.")
        assert_project_in_scope(schedule.project, self.user_companies, self.user_locations)
        return schedule

    def _log(self, action, instance, **kwargs):
        self.audit_logger.log_action(request=self.request, action=action, instance=instance, **kwargs)

    def _changes(self, old, new):
        return self.audit_logger._get_changes(old_data=old, new_data=new)
    
    def utils(self):
        """
        MetadataBuilder contract: ``?static=true`` -> choices and ``companies``;
        ``?calendars=true`` / ``?programs=true`` -> the company of ``?project=<code>``
        (or ``company_id``), paged; ``?schedule_task=true`` needs ``project_schedule_id``.
        """
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('status', ProjectSchedule.SCHEDULE_STATUS_CHOICES)
            builder.add_choices('dependency_type', TaskDependency.DEPENDENCY_TYPE_CHOICES)
            builder.add_choices('milestone_type', Milestone.MILESTONE_TYPE_CHOICES)
            builder.add_choices('task_type_choice', ScheduleTask.TASK_TYPE_CHOICES)
            builder.add_value('companies', CompanyModelSnapshotListSerializer(self.user_company).data)
        if builder.wants('calendars'):
            builder.add_list('calendars', Calendar.objects.filter(company__id=builder.require_project_company()).order_by('name'),
                             ['id', 'name'], ['name'])
        if builder.wants('programs'):
            builder.add_list('programs', Program.objects.filter(company__id=builder.require_project_company()).order_by('name'),
                             ['id', 'code', 'name'], ['code', 'name'])
        if builder.wants('schedule_task'):
            builder.add_list('schedule_task',
                             ScheduleTask.objects.filter(
                                 schedule__id=builder.required_param('project_schedule_id', 'Project schedule'))
                             .order_by('wbs_code', 'task_name'),
                             ['id', 'task_name'], ['task_name', 'wbs_code'])
        return builder.build()

    # ---------------- CRUD ----------------
    def fetch_project_schedules(self):
        project_code = self.request.query_params.get('project')
        if not project_code:
            raise ValidationError("Project code is required")

        # Scope to the caller's companies. Every other method on this class runs
        # `_check_user_company_permission`; this list did not, so a project code
        # from another company returned that company's schedules.
        queryset = (ProjectSchedule.objects
                    .select_related('project', 'project__project_type', 'calendar')
                    .filter(project__project_code=project_code,
                            project__project_type__company__in=self.user_companies,
                            project__project_location__in=self.user_locations))
        search = self.request.query_params.get('search')
        status = self.request.query_params.get('status', 'All')
        
        if search:
            queryset = queryset.filter(Q(project__project_name__icontains=search.strip()) | Q(title__icontains=search.strip()))
        if status and status != 'All':
            queryset = queryset.filter(status=status)

        queryset = queryset.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(queryset, self.request)
        return paginator.get_paginated_response(ProjectScheduleListSerializer(page, many=True).data)

    def get_schedule_detail(self, schedule_id):
        return ProjectScheduleDetailSerializer(self._get_schedule(schedule_id)).data

    @transaction.atomic
    def create_schedule(self, payload):
        project_code = payload.get('project')
        try:
            project = Project.objects.select_related('project_type__company').get(project_code=project_code)
        except Project.DoesNotExist:
            raise ValidationError(f"Project {project_code} not found.")
        company = getattr(getattr(project, 'project_type', None), 'company', None)
        if company:
            SystemManager._check_user_company_permission(self.user_companies, company.pk)

        data = dict(payload)
        if not data.get('version'):
            from django.db.models import Max
            data['version'] = (ProjectSchedule.objects.filter(project=project).aggregate(m=Max('version'))['m'] or 0) + 1
        serializer = ProjectScheduleCreateSerializer(data=data, context={'request': self.request})
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('CREATE', instance)
        return ProjectScheduleDetailSerializer(instance).data

    @transaction.atomic
    def update_schedule(self, schedule_id, payload):
        schedule = self._get_schedule(schedule_id)
        if schedule.is_locked:
            raise ValidationError("Schedule is locked as a baseline and cannot be edited. Create a revision instead.")
        previous = ProjectScheduleDetailSerializer(schedule).data
        serializer = ProjectScheduleUpdateSerializer(schedule, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, ProjectScheduleDetailSerializer(instance).data))
        return ProjectScheduleDetailSerializer(instance).data

    @transaction.atomic
    def delete_schedule(self, schedule_id):
        schedule = self._get_schedule(schedule_id)
        if schedule.tasks.exists():
            raise ValidationError("Cannot delete a schedule that has tasks. Delete its tasks first.")
        self._log('DELETE', schedule)
        schedule.delete()
        return "Schedule deleted successfully."

    # ---------------- baseline / revision ----------------
    @transaction.atomic
    def baseline_schedule(self, schedule_id):
        schedule = self._get_schedule(schedule_id)
        if schedule.is_locked:
            raise ValidationError("Schedule is already baselined/locked.")
        tasks = list(schedule.tasks.all())
        if not tasks:
            raise ValidationError("Cannot baseline an empty schedule.")

        baseline_type = 'original' if not schedule.baseline_snapshots.exists() else 'revised'
        for task in tasks:
            fields = baseline_fields_for_task(task)
            task.baseline_start = fields['baseline_start']
            task.baseline_end = fields['baseline_end']
            task.baseline_duration_days = fields['baseline_duration_days']
            task.save(update_fields=['baseline_start', 'baseline_end', 'baseline_duration_days', 'updated_at'])
            snap = snapshot_values_for_task(task)
            TaskBaselineSnapshot.objects.create(schedule=schedule, task=task, baseline_type=baseline_type, **snap)

        schedule.is_locked = True
        schedule.baseline_type = baseline_type
        schedule.status = 'baseline'
        schedule.baseline_at = now()
        schedule.save(update_fields=['is_locked', 'baseline_type', 'status', 'baseline_at', 'updated_at'])
        self._log('UPDATE', schedule, operation="Baseline frozen",
                  additional_context={'event': 'baseline_freeze', 'baseline_type': baseline_type})
        # Phase 8: a baseline freeze resets schedule variance — invalidate the cockpit.
        try:
            from ..dashboard_feature.refresh import enqueue_refresh
            enqueue_refresh('project', schedule.project.project_code)
        except Exception:  # pragma: no cover - best-effort, never blocks the freeze
            pass
        return ProjectScheduleDetailSerializer(schedule).data

    @transaction.atomic
    def create_revision(self, schedule_id):
        source = self._get_schedule(schedule_id)
        from django.db.models import Max
        next_version = (ProjectSchedule.objects.filter(project=source.project).aggregate(m=Max('version'))['m'] or 0) + 1
        revision = ProjectSchedule.objects.create(
            project=source.project, title=f"{source.title} (rev v{next_version})",
            description=source.description, version=next_version, status='draft',
            baseline_type='current', program=source.program, calendar=source.calendar,
            parent_revision=source, planning_start_date=source.planning_start_date,
            planning_end_date=source.planning_end_date, created_by=source.created_by,
        )
        # Clone tasks (preserve hierarchy) then dependencies + milestones.
        task_map = {}
        source_tasks = list(source.tasks.all().order_by('sort_order'))
        for task in source_tasks:
            clone = ScheduleTask.objects.create(
                schedule=revision, project_work=task.project_work, sort_order=task.sort_order,
                wbs_code=task.wbs_code, task_name=task.task_name, description=task.description,
                task_type=task.task_type, calendar=task.calendar, constraint_type=task.constraint_type,
                constraint_date=task.constraint_date, planned_start=task.planned_start,
                planned_end=task.planned_end, planned_duration_days=task.planned_duration_days,
                progress_percentage=task.progress_percentage, status=task.status,
                weight=task.weight, budget_at_completion=task.budget_at_completion,
                responsible=task.responsible, is_milestone=task.is_milestone,
            )
            task_map[task.id] = clone
        for task in source_tasks:
            if task.parent_task_id and task.parent_task_id in task_map:
                clone = task_map[task.id]
                clone.parent_task = task_map[task.parent_task_id]
                clone.save(update_fields=['parent_task'])
        for dep in TaskDependency.objects.filter(predecessor__schedule=source):
            if dep.predecessor_id in task_map and dep.successor_id in task_map:
                TaskDependency.objects.create(
                    predecessor=task_map[dep.predecessor_id], successor=task_map[dep.successor_id],
                    dependency_type=dep.dependency_type, lag_days=dep.lag_days,
                )
        for ms in source.milestones.all():
            Milestone.objects.create(
                schedule=revision, task=task_map.get(ms.task_id) if ms.task_id else None,
                name=ms.name, milestone_type=ms.milestone_type, status='upcoming',
                target_date=ms.target_date, is_contractual=ms.is_contractual,
                requires_sign_off=ms.requires_sign_off, penalty_clause=ms.penalty_clause,
            )
        self._log('CREATE', revision, operation="Schedule revision created",
                  additional_context={'event': 'schedule_revision', 'parent_revision': str(source.id)})
        return ProjectScheduleDetailSerializer(revision).data

    # ---------------- gantt ----------------
    def get_gantt(self, schedule_id):
        schedule = self._get_schedule(schedule_id)
        # Outline order (1, 2, 2.1, 2.10, 3), not `sort_order` -- that counts
        # within a sibling group, so a flat ordering by it interleaved a first
        # child above the roots it belongs under.
        tasks = sorted(schedule.tasks.select_related('calendar', 'responsible').all(), key=wbs_sort_key)
        deps = TaskDependency.objects.filter(predecessor__schedule=schedule)
        milestones = schedule.milestones.all()
        return {    
            'schedule': ProjectScheduleDetailSerializer(schedule).data,
            'tasks': ScheduleTaskSerializer(tasks, many=True).data,
            'dependencies': TaskDependencySerializer(deps, many=True).data,
            'milestones': MilestoneSerializer(milestones, many=True).data,
        }

    # ---------------- variance ----------------
    @transaction.atomic
    def get_variance(self, schedule_id, persist=False):
        schedule = self._get_schedule(schedule_id)
        as_of_str = self.request.query_params.get('as_of')
        as_of = datetime.strptime(as_of_str, '%Y-%m-%d').date() if as_of_str else now().date()

        rows = []
        worst_finish_slip = 0
        for task in schedule.tasks.all():
            variance = compute_task_variance(task)
            if not variance:
                continue
            row = {'task': str(task.id), 'task_name': task.task_name,
                   **{k: (float(v) if hasattr(v, 'is_finite') else v) for k, v in variance.items()}}
            rows.append(row)
            if variance['finish_variance_days'] > worst_finish_slip:
                worst_finish_slip = variance['finish_variance_days']
            if persist:
                PlanVariance.objects.create(
                    schedule=schedule, task=task, as_of_date=as_of,
                    start_variance_days=variance['start_variance_days'],
                    finish_variance_days=variance['finish_variance_days'],
                    duration_variance_days=variance['duration_variance_days'],
                    progress_variance=variance['progress_variance'], cost_variance=variance['cost_variance'],
                )
        return {
            'schedule_id': str(schedule.id), 'as_of_date': as_of.isoformat(),
            'baseline_type': schedule.baseline_type, 'task_count': len(rows),
            'worst_finish_slip_days': worst_finish_slip, 'variances': rows,
        }

    def get_schedule_history(self, schedule_id):
        schedule = self._get_schedule(schedule_id)
        return build_object_history(schedule, {
            'schedule_id': str(schedule.id), 'title': schedule.title,
            'version': schedule.version, 'status': schedule.status,
        })

    # ---------------- template instantiation ----------------
    @transaction.atomic
    def instantiate_template(self, schedule_id, payload):
        """Materialise a PlanningTemplate's items into ScheduleTasks for this schedule."""
        from collections import defaultdict
        from datetime import timedelta
        from ..models import PlanningTemplate, ScheduleTask
        from ..engine_core.scheduling.calendar_math import resolve_calendar, default_resolved_calendar, add_working_days
        from ..wbs_feature.utils import WBSUtils

        schedule = self._get_schedule(schedule_id)
        if schedule.is_locked:
            raise ValidationError("Cannot instantiate a template into a locked schedule.")
        template_id = payload.get('template') or payload.get('template_id')
        if not template_id:
            raise ValidationError("template is required.")
        try:
            template = PlanningTemplate.objects.prefetch_related('items').get(pk=template_id)
        except PlanningTemplate.DoesNotExist:
            raise ValidationError("Planning template not found.")
        company = self._schedule_company(schedule)
        if company and template.company_id != company.id:
            raise ValidationError("Template belongs to a different company.")

        resolved = resolve_calendar(schedule.calendar) if schedule.calendar_id else default_resolved_calendar()
        anchor = schedule.planning_start_date

        items = list(template.items.all().order_by('sort_order'))
        children = defaultdict(list)
        for item in items:
            children[item.parent_item_id].append(item)

        created = []

        def materialise(item, parent_task):
            is_milestone = item.item_type == 'milestone'
            planned_start = anchor + timedelta(days=item.default_offset_days or 0)
            duration = item.default_duration_days or 1
            planned_end = planned_start if is_milestone else add_working_days(planned_start, duration - 1, resolved)
            task = ScheduleTask.objects.create(
                schedule=schedule, parent_task=parent_task, sort_order=item.sort_order or 0,
                task_name=item.name, task_type=item.item_type, planned_start=planned_start,
                planned_end=planned_end, planned_duration_days=duration, is_milestone=is_milestone,
            )
            created.append(task)
            for child in sorted(children.get(item.id, []), key=lambda x: x.sort_order):
                materialise(child, task)

        for root in sorted(children.get(None, []), key=lambda x: x.sort_order):
            materialise(root, None)

        WBSUtils(self.request)._recompute_structure(schedule)
        self._log('UPDATE', schedule, operation=f"Instantiated template '{template.name}'",
                  additional_context={'event': 'instantiate_template', 'template': str(template.id), 'task_count': len(created)})
        return {'schedule_id': str(schedule.id), 'template': str(template.id), 'created_tasks': len(created)}