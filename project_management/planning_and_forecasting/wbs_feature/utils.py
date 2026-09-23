from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.timezone import now

from audit.mixins import AuditLogMixin
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager

from ..models import ProjectSchedule, ScheduleTask, TaskDependency, Milestone, TaskProgressLog
from ..common import build_object_history
from ..engine_core.scheduling.calendar_math import resolve_calendar, default_resolved_calendar, add_working_days
from ..engine_core.scheduling.wbs import compute_wbs_codes, rollup_summary, detect_dependency_cycle, wbs_sort_key
from ..serializers.wbs_serializer import (
    ScheduleTaskSerializer, ScheduleTaskCreateSerializer, ScheduleTaskUpdateSerializer,
    TaskDependencySerializer, MilestoneSerializer, TaskProgressLogSerializer,
)

import logging
logger = logging.getLogger(__name__)


class WBSUtils:
    """Business logic for WBS tasks, dependencies, milestones and progress."""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company, self.user_companies = self.user_access_service_utils.get_user_company()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    # ---------------- access helpers ----------------
    def _company(self, schedule):
        return getattr(getattr(schedule.project, 'project_type', None), 'company', None)

    def _get_schedule(self, schedule_id):
        schedule = (ProjectSchedule.objects.select_related('project__project_type__company', 'calendar')
                    .filter(pk=schedule_id).first())
        if not schedule:
            raise ProjectSchedule.DoesNotExist(f"Schedule {schedule_id} not found.")
        company = self._company(schedule)
        if company:
            SystemManager._check_user_company_permission(self.user_companies, company.pk)
        return schedule

    def _get_task(self, task_id):
        task = (ScheduleTask.objects.select_related('schedule__project__project_type__company', 'calendar')
                .filter(pk=task_id).first())
        if not task:
            raise ScheduleTask.DoesNotExist(f"Task {task_id} not found.")
        company = self._company(task.schedule)
        if company:
            SystemManager._check_user_company_permission(self.user_companies, company.pk)
        return task

    def _assert_editable(self, schedule):
        if schedule.is_locked:
            raise ValidationError("Schedule is locked as a baseline; tasks cannot be edited. Create a revision.")

    def _log(self, action, instance, **kwargs):
        self.audit_logger.log_action(request=self.request, action=action, instance=instance, **kwargs)

    def _changes(self, old, new):
        return self.audit_logger._get_changes(old_data=old, new_data=new)

    def _resolved_calendar(self, calendar=None, schedule=None):
        cal = calendar or (schedule.calendar if schedule else None)
        return resolve_calendar(cal) if cal else default_resolved_calendar()

    def _compute_planned_end(self, planned_start, planned_end, duration, is_milestone, calendar, schedule):
        """Resolve the planned_end (calendar-aware) when not supplied explicitly."""
        if is_milestone:
            return planned_start
        if planned_end:
            return planned_end
        if planned_start and duration:
            resolved = self._resolved_calendar(calendar, schedule)
            return add_working_days(planned_start, duration - 1, resolved)
        raise ValidationError("Provide planned_end, or planned_start together with planned_duration_days.")

    def _apply_calendar_dates(self, task, schedule):
        """Recompute planned_end from duration (calendar-aware) and normalise milestones."""
        if task.is_milestone or task.task_type == 'milestone':
            task.planned_end = task.planned_start
            task.planned_duration_days = task.planned_duration_days or 1
            return
        resolved = self._resolved_calendar(task.calendar if task.calendar_id else None, schedule)
        if task.planned_duration_days and task.planned_start:
            task.planned_end = add_working_days(task.planned_start, task.planned_duration_days - 1, resolved)

    # ---------------- WBS maintenance ----------------
    def _recompute_structure(self, schedule):
        """Recompute WBS codes and roll up summary tasks for the whole schedule."""
        tasks = list(schedule.tasks.all())
        if not tasks:
            return
        codes = compute_wbs_codes(tasks)
        for task in tasks:
            new_code = codes.get(task.id)
            if new_code and new_code != task.wbs_code:
                ScheduleTask.objects.filter(pk=task.id).update(wbs_code=new_code)

        rollups = rollup_summary(tasks, self._resolved_calendar(schedule=schedule))
        for task in tasks:
            agg = rollups.get(task.id)
            if not agg:
                continue
            # A summary's status follows the progress it just inherited. Without
            # this a parent showed "35%" beside "Not Started", because status is
            # only ever written where progress is logged -- and progress is never
            # logged on a summary.
            fields = {
                'planned_start': agg['start'], 'planned_end': agg['end'],
                'planned_duration_days': agg['duration_days'], 'progress_percentage': agg['progress'],
            }
            if task.status not in ('cancelled', 'on_hold'):
                if agg['progress'] >= 100:
                    fields['status'] = 'completed'
                elif agg['progress'] > 0:
                    fields['status'] = 'in_progress'
                else:
                    fields['status'] = 'not_started'
            ScheduleTask.objects.filter(pk=task.id).update(**fields)

    # ---------------- task CRUD ----------------
    def fetch_tasks(self, as_tree=True):
        schedule_id = self.request.query_params.get('schedule')
        if not schedule_id:
            raise ValidationError("schedule is required")
        schedule = self._get_schedule(schedule_id)
        tasks = sorted(schedule.tasks.select_related('calendar', 'responsible').all(), key=wbs_sort_key)
        serialized = ScheduleTaskSerializer(tasks, many=True).data
        if not as_tree:
            return serialized
        by_id = {row['id']: {**row, 'children': []} for row in serialized}
        roots = []
        for row in by_id.values():
            parent_id = str(row['parent_task']) if row['parent_task'] else None
            if parent_id and parent_id in by_id:
                by_id[parent_id]['children'].append(row)
            else:
                roots.append(row)
        return {'schedule_id': str(schedule.id), 'task_count': len(serialized), 'tasks': roots}

    @transaction.atomic
    def create_task(self, payload):
        schedule = self._get_schedule(payload.get('schedule'))
        self._assert_editable(schedule)
        serializer = ScheduleTaskCreateSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data

        # Validate parent belongs to the same schedule (before persisting).
        parent = validated.get('parent_task')
        if parent and parent.schedule_id != schedule.id:
            raise ValidationError("Parent task must belong to the same schedule.")

        is_milestone = validated.get('is_milestone') or validated.get('task_type') == 'milestone'
        planned_end = self._compute_planned_end(
            validated.get('planned_start'), validated.get('planned_end'),
            validated.get('planned_duration_days'), is_milestone, validated.get('calendar'), schedule,
        )
        if planned_end and validated.get('planned_start') and planned_end < validated['planned_start']:
            raise ValidationError("planned_end cannot be before planned_start.")

        # Append to the end of the sibling group when no explicit order is given,
        # so insertion order (and thus WBS numbering) is stable.
        save_kwargs = {'planned_end': planned_end}
        if not validated.get('sort_order'):
            from django.db.models import Max
            siblings = ScheduleTask.objects.filter(schedule=schedule, parent_task=parent)
            save_kwargs['sort_order'] = (siblings.aggregate(m=Max('sort_order'))['m'] or 0) + 1
        task = serializer.save(**save_kwargs)

        self._recompute_structure(schedule)
        self._log('CREATE', task)
        return ScheduleTaskSerializer(self._get_task(task.id)).data

    @transaction.atomic
    def update_task(self, task_id, payload):
        task = self._get_task(task_id)
        self._assert_editable(task.schedule)
        previous = ScheduleTaskSerializer(task).data
        serializer = ScheduleTaskUpdateSerializer(task, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        task = serializer.save()

        if task.parent_task_id:
            if task.parent_task_id == task.id:
                raise ValidationError("A task cannot be its own parent.")
            if task.parent_task.schedule_id != task.schedule_id:
                raise ValidationError("Parent task must belong to the same schedule.")
        self._apply_calendar_dates(task, task.schedule)
        if task.planned_end and task.planned_start and task.planned_end < task.planned_start:
            raise ValidationError("planned_end cannot be before planned_start.")
        task.save()

        self._recompute_structure(task.schedule)
        self._log('UPDATE', task, changes=self._changes(previous, ScheduleTaskSerializer(self._get_task(task.id)).data))
        return ScheduleTaskSerializer(self._get_task(task.id)).data

    @transaction.atomic
    def delete_task(self, task_id):
        task = self._get_task(task_id)
        self._assert_editable(task.schedule)
        if task.subtasks.exists():
            raise ValidationError("Cannot delete a task that has subtasks. Delete or re-parent them first.")
        schedule = task.schedule
        self._log('DELETE', task)
        task.delete()
        self._recompute_structure(schedule)
        return "Task deleted successfully."

    @transaction.atomic
    def reorder_tasks(self, payload):
        """payload: {schedule, order: [{id, sort_order, parent_task?}]}"""
        schedule = self._get_schedule(payload.get('schedule'))
        self._assert_editable(schedule)
        order = payload.get('order', [])
        if not isinstance(order, list) or not order:
            raise ValidationError("order must be a non-empty list of {id, sort_order}.")
        valid_ids = set(str(i) for i in schedule.tasks.values_list('id', flat=True))
        for row in order:
            tid = str(row.get('id'))
            if tid not in valid_ids:
                raise ValidationError(f"Task {tid} is not part of this schedule.")
            updates = {'sort_order': row.get('sort_order', 0)}
            if 'parent_task' in row:
                updates['parent_task_id'] = row.get('parent_task')
            ScheduleTask.objects.filter(pk=tid).update(**updates)
        self._recompute_structure(schedule)
        self._log('UPDATE', schedule, operation="WBS reordered", additional_context={'event': 'wbs_reorder'})
        return self.fetch_tasks_for_schedule(schedule)

    def fetch_tasks_for_schedule(self, schedule):
        tasks = sorted(schedule.tasks.select_related('calendar', 'responsible').all(), key=wbs_sort_key)
        return {'schedule_id': str(schedule.id), 'task_count': len(tasks),
                'tasks': ScheduleTaskSerializer(tasks, many=True).data}

    # ---------------- progress ----------------
    @transaction.atomic
    def log_progress(self, task_id, payload):
        task = self._get_task(task_id)
        data = dict(payload)
        data['task'] = task.id
        if 'log_date' not in data:
            data['log_date'] = now().date()
        serializer = TaskProgressLogSerializer(data=data,context={'request': self.request})
        serializer.is_valid(raise_exception=True)
        log = serializer.save()

        # Update the task's live progress + status from the latest log.
        task.progress_percentage = log.progress_percentage
        if log.progress_percentage >= 100:
            task.status = 'completed'
            if not task.actual_end:
                task.actual_end = log.log_date
        elif log.progress_percentage > 0 and task.status == 'not_started':
            task.status = 'in_progress'
            if not task.actual_start:
                task.actual_start = log.log_date
        task.save(update_fields=['progress_percentage', 'status', 'actual_start', 'actual_end', 'updated_at'])

        self._recompute_structure(task.schedule)
        self._log('UPDATE', task, operation="Progress logged",
                  additional_context={'event': 'progress_logged', 'progress': float(log.progress_percentage)})
        return TaskProgressLogSerializer(log, context={'request': self.request}).data

    # ---------------- dependencies ----------------
    @transaction.atomic
    def create_dependency(self, payload):
        serializer = TaskDependencySerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        predecessor = self._get_task(serializer.validated_data['predecessor'].id)
        successor_id = serializer.validated_data['successor'].id
        successor = self._get_task(successor_id)
        self._assert_editable(predecessor.schedule)

        if predecessor.schedule_id != successor.schedule_id:
            raise ValidationError("Both tasks must belong to the same schedule.")
        if predecessor.id == successor.id:
            raise ValidationError("A task cannot depend on itself.")

        edges = list(TaskDependency.objects.filter(predecessor__schedule=predecessor.schedule)
                     .values_list('predecessor_id', 'successor_id'))
        if detect_dependency_cycle(edges, predecessor.id, successor.id):
            raise ValidationError("This dependency would create a cycle.")

        instance = serializer.save()
        self._log('CREATE', predecessor, operation=f"Dependency added → {successor.task_name}",
                  additional_context={'event': 'dependency_added'})
        return TaskDependencySerializer(instance).data

    @transaction.atomic
    def delete_dependency(self, dependency_id):
        dep = (TaskDependency.objects.select_related('predecessor__schedule__project__project_type__company')
               .filter(pk=dependency_id).first())
        if not dep:
            raise TaskDependency.DoesNotExist(f"Dependency {dependency_id} not found.")
        company = self._company(dep.predecessor.schedule)
        if company:
            SystemManager._check_user_company_permission(self.user_companies, company.pk)
        self._assert_editable(dep.predecessor.schedule)
        dep.delete()
        return "Dependency deleted successfully."

    # ---------------- milestones ----------------
    @transaction.atomic
    def create_milestone(self, payload):
        schedule = self._get_schedule(payload.get('schedule'))
        self._assert_editable(schedule)
        serializer = MilestoneSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('CREATE', instance)
        return MilestoneSerializer(instance).data

    @transaction.atomic
    def update_milestone(self, milestone_id, payload):
        milestone = self._get_milestone(milestone_id)
        previous = MilestoneSerializer(milestone).data
        serializer = MilestoneSerializer(milestone, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, MilestoneSerializer(instance).data))
        return MilestoneSerializer(instance).data

    @transaction.atomic
    def delete_milestone(self, milestone_id):
        milestone = self._get_milestone(milestone_id)
        self._log('DELETE', milestone)
        milestone.delete()
        return "Milestone deleted successfully."

    @transaction.atomic
    def sign_off_milestone(self, milestone_id, payload):
        milestone = self._get_milestone(milestone_id)
        # Phase-7 quality gate: block sign-off while mandatory acceptance criteria
        # attached to this milestone are unmet (no criteria ⇒ allowed).
        from ..quality_feature.acceptance_guard import assert_acceptance_allowed
        assert_acceptance_allowed(milestone, label="milestone")
        employee_id = payload.get('approved_by')
        milestone.status = 'achieved'
        milestone.actual_date = payload.get('actual_date') or now().date()
        if employee_id:
            from snapshot.models import EmployeeModelSnapshot
            milestone.approved_by = EmployeeModelSnapshot.objects.filter(pk=employee_id).first()
        milestone.approved_at = now()
        milestone.save()
        self._log('APPROVE', milestone, operation="Milestone signed off",
                  additional_context={'event': 'milestone_sign_off'})
        return MilestoneSerializer(milestone).data

    def _get_milestone(self, milestone_id):
        milestone = (Milestone.objects.select_related('schedule__project__project_type__company')
                     .filter(pk=milestone_id).first())
        if not milestone:
            raise Milestone.DoesNotExist(f"Milestone {milestone_id} not found.")
        company = self._company(milestone.schedule)
        if company:
            SystemManager._check_user_company_permission(self.user_companies, company.pk)
        return milestone

    def get_task_history(self, task_id):
        task = self._get_task(task_id)
        return build_object_history(task, {
            'task_id': str(task.id), 'task_name': task.task_name, 'wbs_code': task.wbs_code, 'status': task.status,
        })
