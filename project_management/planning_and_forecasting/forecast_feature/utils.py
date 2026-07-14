"""
Schedule Forecast Engine — service layer (Phase 4).

Thin orchestration over the pure ``engine_core`` algorithms:
loads schedule state into DTOs, runs CPM/PERT, persists the result stores
(``ScheduleAnalysis`` / ``TaskScheduleResult``), writes the CPM fields back onto
``ScheduleTask`` for fast Gantt reads, and audits the run.
"""

import time
from datetime import date, timedelta
from decimal import Decimal

from django.db import transaction
from django.core.exceptions import ValidationError
from django.utils.timezone import now

from audit.mixins import AuditLogMixin
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.pagination_utils import Pagination

from django.db.models import Sum

from ..models import (
    ProjectSchedule, ScheduleTask, TaskDependency, TaskProgressLog, Milestone,
    ScheduleAnalysis, TaskScheduleResult, TaskEstimate, BurnSeries, MilestonePrediction, DelayEvent,
    SimulationRun, ProjectBudget, BudgetVersion, BudgetLine, BudgetActualLink, ForecastSnapshot,
    ResourceAssignment, ResourceAvailability,
)
from ..common import build_object_history
from ..engine_core.scheduling.calendar_math import (
    resolve_calendar, default_resolved_calendar, working_days_between, add_working_days,
    working_days_in_range,
)
from ..engine_core.scheduling.cpm import (
    TaskInput, DependencyInput, compute_cpm,
)
from ..engine_core.scheduling.reschedule import RescheduleTask, reschedule
from ..engine_core.scheduling.reschedule import DependencyInput as RescheduleDependency
from ..engine_core.evm.metrics import evm_indices, planned_value, earned_schedule_days
from ..engine_core.forecasting.strategies import PredictionContext, get_strategy
from ..engine_core.forecasting.burn import build_series, overall_velocity
from ..serializers.forecast_serializer import (
    ScheduleAnalysisSerializer, ScheduleAnalysisDetailSerializer, TaskScheduleResultSerializer,
    ForecastSnapshotSerializer, BurnSeriesSerializer, MilestonePredictionSerializer,
    DelayEventSerializer, SimulationRunSerializer,
)
from snapshot.serializers import CompanyModelSnapshotListSerializer

import logging
logger = logging.getLogger(__name__)


class ScheduleForecastUtils:
    """CPM/PERT analysis for a ProjectSchedule."""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company, self.user_companies = UserAccessServiceUtils(request).get_user_company()

    def utils(self):
        try:
            information = {}
            information['series'] = {
                'burn_down': 'Burn Down',
                'burn_up': 'Burn Up',
                's_curve': 'S Curve'
            }
            information['period'] = {
                'week': 'Week',
                'month': 'Month',
                'quarter': 'Quarter',
            }
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies, many=True).data

            return information
        except Exception:
            raise

    # ---------------- access helpers ----------------
    def _company(self, schedule):
        return getattr(getattr(schedule.project, 'project_type', None), 'company', None)

    def _get_schedule(self, schedule_id):
        schedule = (ProjectSchedule.objects
                    .select_related('project__project_type__company', 'calendar')
                    .filter(pk=schedule_id).first())
        if not schedule:
            raise ProjectSchedule.DoesNotExist(f"Schedule {schedule_id} not found.")
        company = self._company(schedule)
        if company:
            SystemManager._check_user_company_permission(self.user_companies, company.pk)
        return schedule

    def _log(self, action, instance, **kwargs):
        self.audit_logger.log_action(request=self.request, action=action, instance=instance, **kwargs)

    def _resolved_calendar(self, schedule):
        return resolve_calendar(schedule.calendar) if schedule.calendar_id else default_resolved_calendar()

    # ---------------- DTO assembly ----------------
    def _duration_days(self, task, resolved):
        if task.is_milestone or task.task_type == 'milestone':
            return 0
        if task.planned_duration_days:
            return int(task.planned_duration_days)
        if task.planned_start and task.planned_end:
            return max(1, working_days_between(task.planned_start, task.planned_end, resolved))
        return 1

    def _build_inputs(self, schedule):
        """Build CPM DTOs from the schedule's leaf tasks + dependencies.

        Summary tasks are excluded from the CPM network — their dates are rolled
        up from leaves (Phase 1). The scheduler runs on work packages/activities/
        milestones (the tasks that carry duration and dependencies).
        """
        resolved = self._resolved_calendar(schedule)
        all_tasks = list(schedule.tasks.all())
        parent_ids = {t.parent_task_id for t in all_tasks if t.parent_task_id}
        leaf_tasks = [t for t in all_tasks if t.id not in parent_ids]
        leaf_ids = {t.id for t in leaf_tasks}

        estimates = {e.task_id: e for e in TaskEstimate.objects.filter(task_id__in=leaf_ids)}

        task_inputs = []
        for t in leaf_tasks:
            est = estimates.get(t.id)
            task_inputs.append(TaskInput(
                id=t.id,
                duration_days=self._duration_days(t, resolved),
                is_milestone=bool(t.is_milestone or t.task_type == 'milestone'),
                constraint_type=t.constraint_type or 'asap',
                constraint_date=t.constraint_date,
                calendar_id=t.calendar_id,
                optimistic_days=float(est.optimistic_days) if est and est.optimistic_days is not None else None,
                most_likely_days=float(est.most_likely_days) if est and est.most_likely_days is not None else None,
                pessimistic_days=float(est.pessimistic_days) if est and est.pessimistic_days is not None else None,
                planned_finish=t.planned_end,
            ))

        deps = (TaskDependency.objects
                .filter(predecessor__schedule=schedule, successor__schedule=schedule)
                .values_list('predecessor_id', 'successor_id', 'dependency_type', 'lag_days'))
        dep_inputs = [
            DependencyInput(predecessor_id=p, successor_id=s, dependency_type=dt, lag_days=lag)
            for (p, s, dt, lag) in deps if p in leaf_ids and s in leaf_ids
        ]
        return task_inputs, dep_inputs, resolved, {t.id: t for t in leaf_tasks}

    # ---------------- progress / status ----------------
    def _overall_progress(self, leaf_map, resolved):
        total_w = Decimal('0')
        weighted = Decimal('0')
        for t in leaf_map.values():
            dur = Decimal(str(self._duration_days(t, resolved) or 1))
            total_w += dur
            weighted += dur * Decimal(str(t.progress_percentage or 0))
        return (weighted / total_w).quantize(Decimal('0.01')) if total_w else Decimal('0')

    def _status(self, schedule, result):
        finish = result.project_finish
        end = schedule.planning_end_date
        if result.total_float_min < 0:
            return 'delayed'
        if finish and end:
            if finish > end:
                return 'delayed'
            if working_days_between(finish, end, default_resolved_calendar()) <= 3:
                return 'at_risk'
        return 'on_track'

    # ---------------- recalculate ----------------
    @transaction.atomic
    def recalculate(self, schedule_id, payload=None):
        payload = payload or {}
        schedule = self._get_schedule(schedule_id)
        method = (payload.get('method') or 'cpm').lower()
        if method not in ('cpm', 'pert'):
            raise ValidationError("method must be 'cpm' or 'pert'.")
        as_of = payload.get('as_of_date') or now().date()
        if isinstance(as_of, str):
            as_of = date.fromisoformat(as_of)

        task_inputs, dep_inputs, resolved, leaf_map = self._build_inputs(schedule)
        if not task_inputs:
            raise ValidationError("Schedule has no schedulable tasks to analyse.")

        project_start = schedule.planning_start_date or as_of
        started = time.monotonic()
        result = compute_cpm(task_inputs, dep_inputs, resolved_calendar=resolved,
                             project_start=project_start, method=method)
        duration_ms = int((time.monotonic() - started) * 1000)

        # ---- persist header (idempotent per schedule+as_of) ----
        analysis, _ = ScheduleAnalysis.objects.update_or_create(
            schedule=schedule, as_of_date=as_of,
            defaults={
                'method': method,
                'project_finish_date': result.project_finish,
                'critical_path_length_days': result.critical_path_length_days,
                'total_float_min': result.total_float_min,
                'total_float_max': result.total_float_max,
                'overall_progress': self._overall_progress(leaf_map, resolved),
                'status': self._status(schedule, result),
                'computed_by': schedule.created_by,
                'duration_ms': duration_ms,
            },
        )
        analysis.task_results.all().delete()

        # ---- per-task results + write-back ----
        result_rows, task_updates = [], []
        for tid, r in result.tasks.items():
            result_rows.append(TaskScheduleResult(
                analysis=analysis, task_id=tid,
                early_start=r.early_start, early_finish=r.early_finish,
                late_start=r.late_start, late_finish=r.late_finish,
                total_float_days=r.total_float_days, free_float_days=r.free_float_days,
                is_critical=r.is_critical,
                pert_expected_duration=r.pert_expected_duration, pert_variance=r.pert_variance,
                schedule_variance_days=r.schedule_variance_days, predicted_finish=r.predicted_finish,
            ))
            task = leaf_map[tid]
            task.early_start = r.early_start
            task.early_finish = r.early_finish
            task.late_start = r.late_start
            task.late_finish = r.late_finish
            task.total_float_days = r.total_float_days
            task.free_float_days = r.free_float_days
            task.is_critical_path = r.is_critical
            task_updates.append(task)

        TaskScheduleResult.objects.bulk_create(result_rows)
        ScheduleTask.objects.bulk_update(
            task_updates,
            ['early_start', 'early_finish', 'late_start', 'late_finish',
             'total_float_days', 'free_float_days', 'is_critical_path'],
        )

        self._log('GENERATE', schedule, operation="Schedule analysis run",
                  additional_context={'event': 'schedule_analysis', 'method': method,
                                      'as_of': str(as_of), 'duration_ms': duration_ms,
                                      'project_finish': str(result.project_finish)})
        return ScheduleAnalysisDetailSerializer(analysis).data

    # ---------------- reads ----------------
    def _latest_analysis(self, schedule, as_of=None):
        qs = ScheduleAnalysis.objects.filter(schedule=schedule)
        if as_of:
            if isinstance(as_of, str):
                as_of = date.fromisoformat(as_of)
            qs = qs.filter(as_of_date=as_of)
        analysis = qs.order_by('-as_of_date', '-computed_at').first()
        if not analysis:
            raise ScheduleAnalysis.DoesNotExist("No analysis found. Run recalculate first.")
        return analysis

    def get_analysis(self, schedule_id, as_of=None):
        schedule = self._get_schedule(schedule_id)
        return ScheduleAnalysisDetailSerializer(self._latest_analysis(schedule, as_of)).data

    def get_critical_path(self, schedule_id):
        schedule = self._get_schedule(schedule_id)
        analysis = self._latest_analysis(schedule)
        criticals = (analysis.task_results.filter(is_critical=True)
                     .select_related('task').order_by('early_start'))
        return {
            'schedule_id': str(schedule.id),
            'analysis_id': str(analysis.id),
            'as_of_date': str(analysis.as_of_date),
            'project_finish_date': str(analysis.project_finish_date) if analysis.project_finish_date else None,
            'critical_path_length_days': analysis.critical_path_length_days,
            'critical_task_count': criticals.count(),
            'tasks': TaskScheduleResultSerializer(criticals, many=True).data,
        }

    def get_float_analysis(self, schedule_id):
        schedule = self._get_schedule(schedule_id)
        analysis = self._latest_analysis(schedule)
        rows = analysis.task_results.select_related('task').order_by('total_float_days', 'early_start')
        return {
            'schedule_id': str(schedule.id),
            'analysis_id': str(analysis.id),
            'total_float_min': analysis.total_float_min,
            'total_float_max': analysis.total_float_max,
            'tasks': TaskScheduleResultSerializer(rows, many=True).data,
        }

    # ---------------- EVM (Part 2) ----------------
    def _resolve_budget_version(self, schedule):
        """Find the budget linked to this schedule and its reference version.

        Prefers the frozen baseline, then the current working version, then the
        latest. Returns (budget, version) or (None, None) when no budget links.
        """
        budget = (ProjectBudget.objects.filter(linked_schedule=schedule)
                  .order_by('-created_at').first())
        if not budget:
            return None, None
        version = (budget.versions.filter(is_baseline=True).first()
                   or budget.versions.filter(is_current=True).first()
                   or budget.versions.order_by('-version_no').first())
        return budget, version

    def _forecast_end(self, schedule, spi, resolved):
        """SPI-based projected completion date from the planned span."""
        start, end = schedule.planning_start_date, schedule.planning_end_date
        if not (spi and spi > 0 and start and end):
            return None
        planned_days = working_days_between(start, end, resolved)
        from decimal import Decimal, ROUND_CEILING
        forecast_days = int((Decimal(planned_days) / spi).to_integral_value(rounding=ROUND_CEILING))
        return add_working_days(start, max(0, forecast_days - 1), resolved)

    @transaction.atomic
    def compute_evm(self, schedule_id, as_of=None, persist=True):
        schedule = self._get_schedule(schedule_id)
        resolved = self._resolved_calendar(schedule)
        if as_of is None:
            as_of = now().date()
        elif isinstance(as_of, str):
            as_of = date.fromisoformat(as_of)

        project_start = schedule.planning_start_date or as_of
        horizon_end = schedule.planning_end_date or as_of

        # leaf-task progress map (for EV + schedule-only fallback)
        all_tasks = list(schedule.tasks.all())
        parent_ids = {t.parent_task_id for t in all_tasks if t.parent_task_id}
        leaf_map = {t.id: t for t in all_tasks if t.id not in parent_ids}
        overall_fraction = (self._overall_progress(leaf_map, resolved) / Decimal('100')) if leaf_map else Decimal('0')

        budget, version = self._resolve_budget_version(schedule)

        if version:
            lines = list(BudgetLine.objects.filter(version=version).select_related('schedule_task'))
            line_items, ev = [], Decimal('0')
            for line in lines:
                task = line.schedule_task
                amount = Decimal(str(line.planned_amount_base or 0))
                start = task.planned_start if task else None
                end = task.planned_end if task else None
                line_items.append({'amount': amount, 'start': start, 'end': end})
                prog = (Decimal(str(task.progress_percentage or 0)) / Decimal('100')) if task else overall_fraction
                ev += amount * prog
            bac = Decimal(str(version.total_planned_cost or 0))
            pv = planned_value(line_items, as_of, resolved)
            ac = BudgetActualLink.objects.filter(
                budget_line__version=version, actual_date__lte=as_of
            ).aggregate(s=Sum('actual_amount_base'))['s'] or Decimal('0')
            metrics = evm_indices(bac, pv, ev, Decimal(str(ac)))
            sv_days = earned_schedule_days(line_items, ev, as_of, project_start, horizon_end, resolved)
            method, confidence, cost_available = 'cpi', Decimal('0.80'), True
        else:
            # schedule-only: use task working-day duration as the value proxy.
            line_items, ev, bac = [], Decimal('0'), Decimal('0')
            for t in leaf_map.values():
                dur = Decimal(str(self._duration_days(t, resolved) or 1))
                bac += dur
                line_items.append({'amount': dur, 'start': t.planned_start, 'end': t.planned_end})
                ev += dur * (Decimal(str(t.progress_percentage or 0)) / Decimal('100'))
            pv = planned_value(line_items, as_of, resolved)
            metrics = evm_indices(bac, pv, ev, Decimal('0'))
            sv_days = earned_schedule_days(line_items, ev, as_of, project_start, horizon_end, resolved)
            method, confidence, cost_available = 'spi', Decimal('0.40'), False

        spi = metrics['spi']
        forecast_end = self._forecast_end(schedule, spi, resolved)
        overall_pct = (overall_fraction * Decimal('100')).quantize(Decimal('0.01'))

        payload = {
            'planned_value': metrics['pv'], 'earned_value': metrics['ev'],
            'actual_cost': metrics['ac'] if cost_available else None,
            'schedule_performance_index': spi,
            'cost_performance_index': metrics['cpi'] if cost_available else None,
            'estimate_at_completion': metrics['eac'] if cost_available else None,
            'estimate_to_complete': metrics['etc'] if cost_available else None,
            'cost_variance': metrics['cv'] if cost_available else None,
            'vac': metrics['vac'] if cost_available else None,
            'tcpi': metrics['tcpi'] if cost_available else None,
            'schedule_variance_days': sv_days,
            'method': method, 'confidence': confidence,
            'overall_progress_percentage': overall_pct,
            'forecasted_end_date': forecast_end,
        }

        snapshot_data = None
        if persist:
            snapshot, _ = ForecastSnapshot.objects.update_or_create(
                schedule=schedule, snapshot_date=as_of,
                defaults={**payload, 'created_by': schedule.created_by,
                          'description': f"EVM ({method}) as of {as_of}"},
            )
            # keep the analysis SPI in step if an analysis exists for this date
            ScheduleAnalysis.objects.filter(schedule=schedule, as_of_date=as_of).update(spi=spi)
            self._log('GENERATE', schedule, operation="EVM snapshot",
                      additional_context={'event': 'evm_snapshot', 'as_of': str(as_of),
                                          'method': method, 'spi': str(spi) if spi is not None else None})
            snapshot_data = ForecastSnapshotSerializer(snapshot).data

        result = {
            'schedule_id': str(schedule.id), 'as_of_date': str(as_of),
            'budget_linked': bool(version),
            'sv_value': str(metrics['sv']), 'schedule_variance_days': sv_days,
            **{k: (str(v) if v is not None else None) for k, v in metrics.items()},
            'method': method, 'confidence': str(confidence),
            'forecasted_end_date': str(forecast_end) if forecast_end else None,
        }
        if snapshot_data is not None:
            result['snapshot'] = snapshot_data
        return result

    def get_snapshots(self, schedule_id):
        schedule = self._get_schedule(schedule_id)
        snapshots = schedule.forecasts.all().order_by('-snapshot_date')
        return {
            'schedule_id': str(schedule.id),
            'count': snapshots.count(),
            'snapshots': ForecastSnapshotSerializer(snapshots, many=True).data,
        }

    # ---------------- Part 3: completion prediction / burn / milestone slip ----------------
    def _leaf_map(self, schedule):
        all_tasks = list(schedule.tasks.all())
        parent_ids = {t.parent_task_id for t in all_tasks if t.parent_task_id}
        return {t.id: t for t in all_tasks if t.id not in parent_ids}

    def _duration_items(self, leaf_map, resolved):
        return [{'task_id': t.id, 'amount': Decimal(str(self._duration_days(t, resolved) or 1)),
                 'start': t.planned_start, 'end': t.planned_end} for t in leaf_map.values()]

    def _progress_history(self, leaf_ids):
        """{task_id: [(date, fraction 0..1), ...] sorted} from TaskProgressLog."""
        history = {}
        logs = (TaskProgressLog.objects.filter(task_id__in=leaf_ids)
                .order_by('task_id', 'log_date')
                .values_list('task_id', 'log_date', 'progress_percentage'))
        for task_id, log_date, pct in logs:
            history.setdefault(task_id, []).append((log_date, float(pct) / 100.0))
        return history

    def _task_frac_at(self, task, history, d, as_of):
        logs = history.get(task.id)
        if logs:
            frac = 0.0
            for log_date, f in logs:
                if log_date <= d:
                    frac = f
                else:
                    break
            return frac
        # no logs: count current progress only once we've reached as_of
        return (float(task.progress_percentage or 0) / 100.0) if d >= as_of else 0.0

    def _actual_value_at(self, items, leaf_map, history, d, as_of):
        total = Decimal('0')
        for it in items:
            task = leaf_map[it['task_id']]
            total += it['amount'] * Decimal(str(self._task_frac_at(task, history, d, as_of)))
        return total

    def _schedule_progress_points(self, items, leaf_map, history, as_of):
        """Schedule-level (date, fraction) series from the union of log dates."""
        scope = sum((it['amount'] for it in items), Decimal('0')) or Decimal('1')
        dates = sorted({ld for logs in history.values() for ld, _ in logs})
        points = []
        for d in dates:
            actual = self._actual_value_at(items, leaf_map, history, d, as_of)
            points.append((d, float(actual / scope)))
        return points

    def get_completion_prediction(self, schedule_id, method='composite'):
        schedule = self._get_schedule(schedule_id)
        resolved = self._resolved_calendar(schedule)
        as_of = now().date()
        leaf_map = self._leaf_map(schedule)
        if not leaf_map:
            raise ValidationError("Schedule has no schedulable tasks to predict.")
        items = self._duration_items(leaf_map, resolved)
        history = self._progress_history(list(leaf_map.keys()))
        overall = float(self._overall_progress(leaf_map, resolved) / Decimal('100'))

        # SPI + earned-schedule SV-days (no persistence)
        evm = self.compute_evm(schedule_id, as_of, persist=False)
        spi = float(evm['spi']) if evm.get('spi') else None
        sv_days = evm.get('schedule_variance_days')

        ctx = PredictionContext(
            planned_start=schedule.planning_start_date, planned_end=schedule.planning_end_date,
            as_of=as_of, overall_progress=overall, spi=spi, schedule_variance_days=sv_days,
            progress_points=self._schedule_progress_points(items, leaf_map, history, as_of),
            resolved=resolved,
        )
        strategy = get_strategy(method)
        result = strategy.predict(ctx)
        return {
            'schedule_id': str(schedule.id), 'method': strategy.name, 'as_of_date': str(as_of),
            'planned_end_date': str(schedule.planning_end_date) if schedule.planning_end_date else None,
            'overall_progress': round(overall * 100, 2),
            'predicted_finish': result.predicted_finish.isoformat() if result and result.predicted_finish else None,
            'confidence': result.confidence if result else None,
            'detail': result.detail if result else {'note': 'insufficient data for the requested method'},
        }

    @transaction.atomic
    def generate_burn(self, schedule_id, series_type='burn_down', period='week'):
        if series_type not in ('burn_down', 'burn_up', 's_curve'):
            raise ValidationError("series_type must be burn_down, burn_up or s_curve.")
        schedule = self._get_schedule(schedule_id)
        resolved = self._resolved_calendar(schedule)
        as_of = now().date()
        leaf_map = self._leaf_map(schedule)
        if not leaf_map:
            raise ValidationError("Schedule has no schedulable tasks for a burn chart.")
        items = self._duration_items(leaf_map, resolved)
        history = self._progress_history(list(leaf_map.keys()))
        scope_total = sum((it['amount'] for it in items), Decimal('0'))

        start = schedule.planning_start_date or as_of
        end = min(as_of, schedule.planning_end_date) if schedule.planning_end_date else as_of
        if end < start:
            end = start
        # weekly (or monthly/quarterly) bucket dates across [start, end], always include `end`
        step = {'week': 7, 'month': 30, 'quarter': 90}.get(period, 7)
        bucket_dates, cursor = [], start
        while cursor < end:
            bucket_dates.append(cursor)
            cursor = cursor + timedelta(days=step)
        bucket_dates.append(end)

        bucket_totals = [{
            'date': d,
            'planned': planned_value(items, d, resolved),
            'actual': self._actual_value_at(items, leaf_map, history, d, as_of),
        } for d in bucket_dates]

        points = build_series(bucket_totals, series_type, scope_total, resolved)

        # replace prior rows for this series
        BurnSeries.objects.filter(schedule=schedule, series_type=series_type).delete()
        rows = [BurnSeries(
            schedule=schedule, series_type=series_type, as_of_date=p.as_of_date,
            planned_value=p.planned_value, actual_value=p.actual_value,
            scope_total=p.scope_total, remaining=p.remaining, velocity=p.velocity,
        ) for p in points]
        BurnSeries.objects.bulk_create(rows)
        self._log('GENERATE', schedule, operation=f"Burn series ({series_type})",
                  additional_context={'event': 'burn_series', 'series_type': series_type, 'points': len(rows)})
        return {
            'schedule_id': str(schedule.id), 'series_type': series_type, 'period': period,
            'scope_total': str(scope_total),
            'velocity': str(overall_velocity(
                self._schedule_progress_points(items, leaf_map, history, as_of), resolved)),
            'points': BurnSeriesSerializer(
                BurnSeries.objects.filter(schedule=schedule, series_type=series_type).order_by('as_of_date'),
                many=True).data,
        }

    def _signed_wd(self, a, b, resolved):
        if not a or not b or a == b:
            return 0
        if b > a:
            return working_days_between(a, b, resolved) - 1
        return -(working_days_between(b, a, resolved) - 1)

    @transaction.atomic
    def predict_milestones(self, schedule_id):
        schedule = self._get_schedule(schedule_id)
        resolved = self._resolved_calendar(schedule)
        analysis = self._latest_analysis(schedule)
        results = {r.task_id: r for r in analysis.task_results.all()}

        milestones = Milestone.objects.filter(schedule=schedule).select_related('task')
        analysis.milestone_predictions.all().delete()
        rows = []
        for ms in milestones:
            result = results.get(ms.task_id) if ms.task_id else None
            predicted = result.predicted_finish if result else None
            slip = self._signed_wd(ms.target_date, predicted, resolved) if predicted else 0
            if slip <= 0:
                risk = 'low'
            elif slip <= 5:
                risk = 'medium'
            else:
                risk = 'high'
            rows.append(MilestonePrediction(
                analysis=analysis, milestone=ms, target_date=ms.target_date,
                predicted_date=predicted, slip_days=slip,
                confidence=Decimal('0.60') if predicted else None, risk_level=risk,
            ))
        MilestonePrediction.objects.bulk_create(rows)
        self._log('GENERATE', schedule, operation="Milestone predictions",
                  additional_context={'event': 'milestone_prediction', 'count': len(rows)})
        return {
            'schedule_id': str(schedule.id), 'analysis_id': str(analysis.id),
            'count': len(rows),
            'predictions': MilestonePredictionSerializer(
                analysis.milestone_predictions.select_related('milestone').order_by('target_date'),
                many=True).data,
        }

    # ---------------- Part 4: auto-reschedule ----------------
    def _reschedule_resources(self, schedule, leaf_map, horizon_start, horizon_end):
        """resources_by_task (hard bookings) + busy_by_resource (blackout dates) from Phase 2."""
        assignments = (ResourceAssignment.objects
                       .filter(task_id__in=leaf_map.keys(), booking_type='hard', resource__isnull=False)
                       .values_list('task_id', 'resource_id'))
        resources_by_task, resource_ids = {}, set()
        for task_id, resource_id in assignments:
            resources_by_task.setdefault(task_id, []).append(resource_id)
            resource_ids.add(resource_id)

        busy_by_resource = {}
        if resource_ids:
            blackout = (ResourceAvailability.objects
                        .filter(resource_id__in=resource_ids, date__gte=horizon_start, date__lte=horizon_end)
                        .exclude(reason='working')
                        .values_list('resource_id', 'date'))
            for resource_id, d in blackout:
                busy_by_resource.setdefault(resource_id, set()).add(d)
        return resources_by_task, busy_by_resource

    @transaction.atomic
    def auto_reschedule(self, schedule_id, payload=None):
        payload = payload or {}
        schedule = self._get_schedule(schedule_id)
        mode = (payload.get('mode') or 'keep_logic').lower()
        if mode not in ('keep_logic', 'resource_constrained'):
            raise ValidationError("mode must be 'keep_logic' or 'resource_constrained'.")
        apply = str(payload.get('apply', False)).lower() == 'true'
        if apply and schedule.is_locked:
            raise ValidationError("Schedule is locked as a baseline; create a revision before rescheduling.")
        resolved = self._resolved_calendar(schedule)
        data_date = payload.get('data_date') or now().date()
        if isinstance(data_date, str):
            data_date = date.fromisoformat(data_date)

        leaf_map = self._leaf_map(schedule)
        if not leaf_map:
            raise ValidationError("Schedule has no schedulable tasks to reschedule.")

        rtasks = [RescheduleTask(
            id=t.id, duration_days=self._duration_days(t, resolved),
            is_milestone=bool(t.is_milestone or t.task_type == 'milestone'),
            constraint_type=t.constraint_type or 'asap', constraint_date=t.constraint_date,
            progress=float(t.progress_percentage or 0) / 100.0,
            actual_start=t.actual_start, actual_end=t.actual_end,
            planned_start=t.planned_start, planned_end=t.planned_end,
        ) for t in leaf_map.values()]
        deps = [RescheduleDependency(p, s, dt, lag) for (p, s, dt, lag) in
                TaskDependency.objects.filter(predecessor__schedule=schedule, successor__schedule=schedule)
                .values_list('predecessor_id', 'successor_id', 'dependency_type', 'lag_days')
                if p in leaf_map and s in leaf_map]

        resources_by_task, busy_by_resource = ({}, {})
        if mode == 'resource_constrained':
            horizon_start = schedule.planning_start_date or data_date
            horizon_end = schedule.planning_end_date or add_working_days(data_date, 365, resolved)
            resources_by_task, busy_by_resource = self._reschedule_resources(
                schedule, leaf_map, horizon_start, horizon_end)

        changes = reschedule(rtasks, deps, resolved, data_date, mode,
                             resources_by_task=resources_by_task, busy_by_resource=busy_by_resource)
        moved = [c for c in changes.values() if c.moved]

        diff = [{
            'task_id': str(c.id), 'task_name': leaf_map[c.id].task_name,
            'old_start': c.old_start.isoformat() if c.old_start else None,
            'old_end': c.old_end.isoformat() if c.old_end else None,
            'new_start': c.new_start.isoformat() if c.new_start else None,
            'new_end': c.new_end.isoformat() if c.new_end else None,
        } for c in sorted(moved, key=lambda c: (c.new_start or date.max))]

        result = {
            'schedule_id': str(schedule.id), 'mode': mode, 'data_date': str(data_date),
            'applied': apply, 'changed_count': len(moved), 'diff': diff,
        }
        if not apply:
            return result

        # ---- apply: mutate tasks, audit each, then re-run CPM ----
        for c in moved:
            task = leaf_map[c.id]
            old = {'planned_start': str(task.planned_start), 'planned_end': str(task.planned_end)}
            task.planned_start = c.new_start
            task.planned_end = c.new_end
            if c.new_start and c.new_end:
                task.planned_duration_days = working_days_between(c.new_start, c.new_end, resolved)
            task.save(update_fields=['planned_start', 'planned_end', 'planned_duration_days', 'updated_at'])
            self._log('UPDATE', task, operation="Auto-rescheduled",
                      changes=self._changes(old, {'planned_start': str(c.new_start), 'planned_end': str(c.new_end)}),
                      additional_context={'event': 'auto_reschedule', 'mode': mode})
        self._log('UPDATE', schedule, operation="Auto-reschedule applied",
                  additional_context={'event': 'auto_reschedule_apply', 'mode': mode, 'changed': len(moved)})

        analysis = self.recalculate(schedule_id, {'as_of_date': str(data_date)})
        result['analysis'] = analysis
        return result

    # ---------------- Part 4: delay events ----------------
    def _get_delay(self, delay_id):
        delay = (DelayEvent.objects.select_related('schedule__project__project_type__company')
                 .filter(pk=delay_id).first())
        if not delay:
            raise DelayEvent.DoesNotExist(f"Delay event {delay_id} not found.")
        company = self._company(delay.schedule)
        if company:
            SystemManager._check_user_company_permission(self.user_companies, company.pk)
        return delay

    def _is_task_critical(self, schedule, task_id):
        if not task_id:
            return False
        analysis = (ScheduleAnalysis.objects.filter(schedule=schedule)
                    .order_by('-as_of_date', '-computed_at').first())
        if not analysis:
            return False
        return analysis.task_results.filter(task_id=task_id, is_critical=True).exists()
    
    def delay_utils(self):
        try:
            information = {}
            schedule_id = self.request.query_params.get('schedule_id')
            information['delay_type'] = dict(DelayEvent.DELAY_TYPE_CHOICES)
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies, many=True).data
            if schedule_id:
                information['schedule_task'] = list(ScheduleTask.objects.filter(schedule__id=schedule_id).values('id', 'task_name'))
            return information
        except Exception:
            raise

    def fetch_delay_events(self, schedule_id):
        schedule = self._get_schedule(schedule_id)
        events = schedule.delay_events.all().order_by('-start_date')
        paginator = Pagination()
        page = paginator.paginate_queryset(events, self.request)
        paginated = paginator.get_paginated_response(DelayEventSerializer(page, many=True).data)
        return {'schedule_id': str(schedule.id), 'count': paginated['count'],
                'delay_events': paginated}

    @transaction.atomic
    def create_delay_event(self, payload):
        schedule = self._get_schedule(payload.get('schedule'))
        serializer = DelayEventSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        task = serializer.validated_data.get('task')
        impact = self._is_task_critical(schedule, task.id if task else None)
        instance = serializer.save(impact_on_critical=impact)
        self._log('CREATE', instance, operation=f"Delay recorded ({instance.delay_type})",
                  additional_context={'event': 'delay_event', 'impact_on_critical': impact})
        return DelayEventSerializer(instance).data

    @transaction.atomic
    def update_delay_event(self, delay_id, payload):
        delay = self._get_delay(delay_id)
        previous = DelayEventSerializer(delay).data
        serializer = DelayEventSerializer(delay, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        instance.impact_on_critical = self._is_task_critical(instance.schedule, instance.task_id)
        instance.save(update_fields=['impact_on_critical', 'updated_at'])
        self._log('UPDATE', instance, changes=self._changes(previous, DelayEventSerializer(instance).data),
                  operation="Delay updated")
        return DelayEventSerializer(instance).data

    @transaction.atomic
    def delete_delay_event(self, delay_id):
        delay = self._get_delay(delay_id)
        self._log('DELETE', delay)
        delay.delete()
        return "Delay event deleted successfully."

    def _changes(self, old, new):
        return self.audit_logger._get_changes(old_data=old, new_data=new)

    # ---------------- Part 5: Monte-Carlo simulation ----------------
    @transaction.atomic
    def queue_simulation(self, schedule_id, payload=None):
        payload = payload or {}
        schedule = self._get_schedule(schedule_id)
        method = (payload.get('method') or 'pert_3point').lower()
        if method not in ('pert_3point', 'triangular', 'beta'):
            raise ValidationError("method must be pert_3point, triangular or beta.")
        try:
            iterations = int(payload.get('iterations', 1000))
        except (TypeError, ValueError):
            raise ValidationError("iterations must be an integer.")
        if iterations < 100 or iterations > 10000:
            raise ValidationError("iterations must be between 100 and 10000.")
        if not schedule.tasks.exists():
            raise ValidationError("Schedule has no tasks to simulate.")

        run = SimulationRun.objects.create(
            schedule=schedule, iterations=iterations, method=method,
            status='queued', run_by=schedule.created_by,
        )
        self._log('GENERATE', schedule, operation="Monte-Carlo simulation queued",
                  additional_context={'event': 'simulation_queued', 'simulation_id': str(run.id),
                                      'iterations': iterations, 'method': method})

        from ..tasks import run_simulation_task
        transaction.on_commit(lambda: run_simulation_task.delay(str(run.id)))
        return SimulationRunSerializer(run).data

    def get_simulation(self, simulation_id):
        run = (SimulationRun.objects.select_related('schedule__project__project_type__company')
               .filter(pk=simulation_id).first())
        if not run:
            raise SimulationRun.DoesNotExist(f"Simulation {simulation_id} not found.")
        company = self._company(run.schedule)
        if company:
            SystemManager._check_user_company_permission(self.user_companies, company.pk)
        return SimulationRunSerializer(run).data

    def fetch_simulations(self, schedule_id):
        schedule = self._get_schedule(schedule_id)
        runs = schedule.simulations.all().order_by('-run_at')
        return {'schedule_id': str(schedule.id), 'count': runs.count(),
                'simulations': SimulationRunSerializer(runs, many=True).data}

    def get_schedule_history(self, schedule_id):
        schedule = self._get_schedule(schedule_id)
        return build_object_history(schedule, {
            'schedule_id': str(schedule.id), 'title': schedule.title, 'status': schedule.status,
        })
