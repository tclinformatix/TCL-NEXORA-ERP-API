"""
Celery tasks for the Planning & Forecasting module (Phase 4).

Heavy/async schedule computation runs here, never inline in a request:
- ``run_simulation_task`` — Monte-Carlo schedule simulation (writes a ``SimulationRun``).
- ``nightly_forecast_refresh_task`` — periodic CPM recalc + EVM snapshot for active schedules
  (wire to django_celery_beat when desired).
"""

import logging
from datetime import date

from celery import shared_task
from django.db import transaction
from django.utils.timezone import now, localdate

logger = logging.getLogger(__name__)


def _build_sim_inputs(schedule):
    """Assemble (sim_tasks, dependencies, resolved_calendar, project_start) from a schedule."""
    from .models import TaskDependency, TaskEstimate
    from .engine_core.scheduling.calendar_math import (
        resolve_calendar, default_resolved_calendar, working_days_between,
    )
    from .engine_core.simulation.montecarlo import SimTask

    resolved = resolve_calendar(schedule.calendar) if schedule.calendar_id else default_resolved_calendar()
    all_tasks = list(schedule.tasks.all())
    parent_ids = {t.parent_task_id for t in all_tasks if t.parent_task_id}
    leaf = [t for t in all_tasks if t.id not in parent_ids]
    leaf_ids = {t.id for t in leaf}
    estimates = {e.task_id: e for e in TaskEstimate.objects.filter(task_id__in=leaf_ids)}

    def duration(t):
        if t.is_milestone or t.task_type == 'milestone':
            return 0
        if t.planned_duration_days:
            return int(t.planned_duration_days)
        if t.planned_start and t.planned_end:
            return max(1, working_days_between(t.planned_start, t.planned_end, resolved))
        return 1

    sim_tasks = []
    for t in leaf:
        est = estimates.get(t.id)
        sim_tasks.append(SimTask(
            id=t.id, planned_duration_days=duration(t),
            is_milestone=bool(t.is_milestone or t.task_type == 'milestone'),
            constraint_type=t.constraint_type or 'asap', constraint_date=t.constraint_date,
            optimistic_days=float(est.optimistic_days) if est and est.optimistic_days is not None else None,
            most_likely_days=float(est.most_likely_days) if est and est.most_likely_days is not None else None,
            pessimistic_days=float(est.pessimistic_days) if est and est.pessimistic_days is not None else None,
        ))
    deps = [(p, s, dt, lag) for (p, s, dt, lag) in
            TaskDependency.objects.filter(predecessor__schedule=schedule, successor__schedule=schedule)
            .values_list('predecessor_id', 'successor_id', 'dependency_type', 'lag_days')
            if p in leaf_ids and s in leaf_ids]
    project_start = schedule.planning_start_date or now().date()
    return sim_tasks, deps, resolved, project_start


@shared_task(bind=True, max_retries=1)
def run_simulation_task(self, simulation_run_id):
    """Execute a queued Monte-Carlo SimulationRun and persist the distribution."""
    from .models import SimulationRun
    from .engine_core.simulation.montecarlo import run_simulation

    run = SimulationRun.objects.filter(pk=simulation_run_id).first()
    if not run:
        logger.warning(f"SimulationRun {simulation_run_id} not found.")
        return None

    run.status = 'running'
    run.save(update_fields=['status'])
    try:
        sim_tasks, deps, resolved, project_start = _build_sim_inputs(run.schedule)
        if not sim_tasks:
            raise ValueError("Schedule has no schedulable tasks to simulate.")
        result = run_simulation(sim_tasks, deps, resolved, project_start,
                                iterations=run.iterations, method=run.method)
        run.p10_finish = result.p10_finish
        run.p50_finish = result.p50_finish
        run.p80_finish = result.p80_finish
        run.p90_finish = result.p90_finish
        run.mean_finish = result.mean_finish
        run.std_dev_days = result.std_dev_days
        run.critical_index = result.critical_index
        run.status = 'done'
        run.completed_at = now()
        run.error_message = None
        run.save()
        return str(run.id)
    except Exception as e:
        logger.error(f"SimulationRun {simulation_run_id} failed: {e}", exc_info=True)
        run.status = 'failed'
        run.error_message = str(e)[:2000]
        run.completed_at = now()
        run.save(update_fields=['status', 'error_message', 'completed_at'])
        return None


def recompute_cpm_writeback(schedule):
    """Run CPM for a schedule and write ES/EF/LS/LF + float + is_critical_path back onto its
    leaf tasks. Engine-only (no request/audit) — used by the beat task. Idempotent."""
    from .models import ScheduleTask, TaskDependency
    from .engine_core.scheduling.calendar_math import (
        resolve_calendar, default_resolved_calendar, working_days_between,
    )
    from .engine_core.scheduling.cpm import TaskInput, DependencyInput, compute_cpm

    resolved = resolve_calendar(schedule.calendar) if schedule.calendar_id else default_resolved_calendar()
    all_tasks = list(schedule.tasks.all())
    parent_ids = {t.parent_task_id for t in all_tasks if t.parent_task_id}
    leaf = {t.id: t for t in all_tasks if t.id not in parent_ids}
    if not leaf:
        return 0

    def duration(t):
        if t.is_milestone or t.task_type == 'milestone':
            return 0
        if t.planned_duration_days:
            return int(t.planned_duration_days)
        if t.planned_start and t.planned_end:
            return max(1, working_days_between(t.planned_start, t.planned_end, resolved))
        return 1

    tinputs = [TaskInput(
        id=t.id, duration_days=duration(t),
        is_milestone=bool(t.is_milestone or t.task_type == 'milestone'),
        constraint_type=t.constraint_type or 'asap', constraint_date=t.constraint_date,
        planned_finish=t.planned_end,
    ) for t in leaf.values()]
    deps = [DependencyInput(p, s, dt, lag) for (p, s, dt, lag) in
            TaskDependency.objects.filter(predecessor__schedule=schedule, successor__schedule=schedule)
            .values_list('predecessor_id', 'successor_id', 'dependency_type', 'lag_days')
            if p in leaf and s in leaf]
    result = compute_cpm(tinputs, deps, resolved, project_start=schedule.planning_start_date)

    updates = []
    for tid, r in result.tasks.items():
        t = leaf[tid]
        t.early_start, t.early_finish = r.early_start, r.early_finish
        t.late_start, t.late_finish = r.late_start, r.late_finish
        t.total_float_days, t.free_float_days = r.total_float_days, r.free_float_days
        t.is_critical_path = r.is_critical
        updates.append(t)
    ScheduleTask.objects.bulk_update(
        updates, ['early_start', 'early_finish', 'late_start', 'late_finish',
                  'total_float_days', 'free_float_days', 'is_critical_path'])
    return len(updates)


@shared_task(bind=True)
def nightly_forecast_refresh_task(self):
    """Recompute CPM write-back for every active schedule (wire to django_celery_beat)."""
    from .models import ProjectSchedule
    refreshed = 0
    for schedule in ProjectSchedule.objects.filter(status='active').iterator():
        try:
            recompute_cpm_writeback(schedule)
            refreshed += 1
        except Exception as e:  # pragma: no cover - defensive
            logger.error(f"Nightly refresh skipped {schedule.id}: {e}", exc_info=True)
    return {'schedules_refreshed': refreshed}


# ---------------------------------------------------------------------------
# Phase 5 — Risk Management periodic tasks (wire to django_celery_beat)
# ---------------------------------------------------------------------------

@shared_task(bind=True)
def risk_review_reminder_task(self, as_of=None):
    """
    Notify owners of open risks whose ``next_review_date`` is due (≤ today).
    Best-effort HRM notifications — never raises. Returns the count notified.
    """
    from .models import Risk
    from sync_consumer.utils import HRMServiceClient

    today = date.fromisoformat(as_of) if as_of else now().date()
    open_statuses = ('identified', 'assessed', 'planned', 'in_treatment', 'occurred')
    due = (Risk.objects.select_related('owner', 'company')
           .filter(next_review_date__isnull=False, next_review_date__lte=today,
                   status__in=open_statuses, owner__isnull=False))
    notified = 0
    client = HRMServiceClient()
    for risk in due.iterator():
        try:
            client.post('sync_provider/send-notification/', {
                'employee_id': risk.owner.employee_id,
                'company_id': risk.owner.company_reference_id,
                'link': f"project-management/risk-management/register/{risk.pk}?company_id={risk.company_id}",
                'title': f"Risk review due: {risk.risk_ref}",
                'description': f"Risk {risk.risk_ref} ({risk.priority}) is due for review on {risk.next_review_date}.",
            })
            notified += 1
        except Exception as e:  # pragma: no cover - defensive
            logger.warning(f"Risk review reminder not sent for {risk.pk}: {e}")
    return {'risks_due': due.count(), 'notified': notified}


@shared_task(bind=True)
def risk_exposure_recompute_task(self):
    """
    Recompute per-company open-risk exposure (heatmap/exposure refresh hook). The
    analytics are live-computed on request; this periodic pass logs a summary and is
    the seam where a materialised exposure-snapshot table would be written later.
    """
    from collections import defaultdict
    from .models import Risk
    from .engine_core.risk_scoring.analytics import total_exposure

    open_statuses = ('identified', 'assessed', 'planned', 'in_treatment', 'occurred')
    by_company = defaultdict(list)
    for risk in Risk.objects.filter(status__in=open_statuses).iterator():
        by_company[risk.company_id].append(risk)

    summary = {}
    for company_id, risks in by_company.items():
        exposure = total_exposure(risks)
        summary[str(company_id)] = {'risk_count': exposure['risk_count'],
                                    'score_exposure': exposure['score_exposure']}
        logger.info(f"Risk exposure (company {company_id}): {exposure['risk_count']} open, "
                    f"score_exposure={exposure['score_exposure']}")
    return {'companies': len(summary), 'summary': summary}


# ---------------------------------------------------------------------------
# Phase 6 — Stakeholder Management periodic tasks (wire to django_celery_beat)
# ---------------------------------------------------------------------------

@shared_task(bind=True)
def communication_activity_dispatch_task(self, as_of=None):
    """
    Dispatch due recurring communication activities to their audience stakeholders,
    then advance each activity's ``next_due_date`` (non-recurring activities are
    marked ``done``). Best-effort HRM notifications — never raises. Returns counts.
    """
    from .models import CommunicationActivity
    from .engine_core.stakeholder.communication import next_due
    from .stakeholder_feature.notify import dispatch_notification

    today = date.fromisoformat(as_of) if as_of else now().date()
    due = (CommunicationActivity.objects
           .filter(status='active', next_due_date__isnull=False, next_due_date__lte=today)
           .select_related('plan', 'plan__project').prefetch_related('audience__employee'))

    dispatched = 0
    activities_processed = 0
    for activity in due.iterator(chunk_size=200):
        activities_processed += 1
        company_id = activity.plan.company_id
        link = (f"project-management/stakeholder-management/communication-plans/"
                f"{activity.plan_id}?company_id={company_id}")
        for stakeholder in activity.audience.all():
            # External stakeholders have no ERP employee; they are reached by email
            # only (out of scope for the HRM in-app channel) — skip the dispatch.
            if not stakeholder.employee_id:
                continue
            dispatch_notification(
                recipient_employee=stakeholder.employee,
                title=f"{activity.title}",
                body=f"Scheduled communication ({activity.get_channel_display()}) from plan "
                     f"'{activity.plan.name}'.",
                category='comm_activity', link=link, content_object=activity,
            )
            dispatched += 1

        # Roll the schedule forward (or close a one-off).
        upcoming = next_due(activity.next_due_date, activity.frequency)
        if upcoming is None:
            activity.status = 'done'
            activity.save(update_fields=['status', 'updated_at'])
        else:
            activity.next_due_date = upcoming
            activity.save(update_fields=['next_due_date', 'updated_at'])

    return {'activities_processed': activities_processed, 'notifications_dispatched': dispatched}


@shared_task(bind=True)
def meeting_action_item_reminder_task(self, as_of=None):
    """
    Flag open meeting action items whose ``due_date`` has passed as ``overdue`` and
    notify their owner (best-effort via HRM). Returns counts.
    """
    from .models import MeetingActionItem
    from .stakeholder_feature.notify import dispatch_notification

    today = date.fromisoformat(as_of) if as_of else now().date()
    overdue = (MeetingActionItem.objects
               .filter(due_date__isnull=False, due_date__lt=today,
                       status__in=('open', 'in_progress'))
               .select_related('meeting', 'meeting__company', 'owner'))

    flagged = 0
    notified = 0
    for item in overdue.iterator(chunk_size=200):
        item.status = 'overdue'
        item.save(update_fields=['status', 'updated_at'])
        flagged += 1
        if item.owner_id:
            company_id = item.meeting.company_id
            link = (f"project-management/stakeholder-management/meetings/"
                    f"{item.meeting_id}?company_id={company_id}")
            dispatch_notification(
                recipient_employee=item.owner,
                title="Action item overdue",
                body=f"Action item from meeting '{item.meeting.title}' is overdue "
                     f"(due {item.due_date}): {item.description[:200]}",
                category='meeting', link=link, content_object=item,
            )
            notified += 1
    return {'action_items_flagged': flagged, 'owners_notified': notified}


# ───────────────────────── Phase 7 — Quality ─────────────────────────
@shared_task(bind=True)
def quality_kpi_snapshot_task(self, company_id=None, as_of=None):
    """
    Materialise ``QualityKPISnapshot`` rows. For each company (or just ``company_id``)
    builds a company-wide snapshot plus one per active project (project-scoped material
    QC rollup). Returns counts. Pure computation lives in ``engine_core.quality.kpis``.
    """
    from snapshot.models import CompanyModelSnapShot
    from project_management.models import Project
    from .models import QualityKPISnapshot
    from .engine_core.quality.kpis import compute_quality_kpis
    from .quality_feature.utils import QualityKPIUtils

    today = date.fromisoformat(as_of) if as_of else localdate()
    companies = (CompanyModelSnapShot.objects.filter(pk=company_id) if company_id
                 else CompanyModelSnapShot.objects.all())

    snapshots = 0
    for company in companies.iterator(chunk_size=100):
        targets = [None] + list(
            Project.objects.filter(project_type__company=company).iterator(chunk_size=200))
        for project in targets:
            counts = QualityKPIUtils._gather_counts(company, project, today)
            kpis = compute_quality_kpis(counts)
            QualityKPISnapshot.objects.update_or_create(
                company=company, project=project, as_of_date=today, defaults=kpis)
            snapshots += 1
    logger.info("quality_kpi_snapshot_task: wrote %s snapshots as of %s", snapshots, today)
    return {'snapshots': snapshots, 'as_of': str(today)}


@shared_task(bind=True)
def quality_overdue_reminder_task(self, as_of=None):
    """
    Flag overdue CAPAs (past ``due_date``, not verified/closed) as ``overdue`` and notify
    their owner; notify assignees of overdue open defects. Best-effort. Returns counts.
    """
    from .models import CorrectivePreventiveAction, Defect
    from .engine_core.quality import defect_state
    from .stakeholder_feature.notify import dispatch_notification

    today = date.fromisoformat(as_of) if as_of else localdate()
    capa_flagged = capa_notified = defect_notified = 0

    overdue_capa = (CorrectivePreventiveAction.objects
                    .filter(due_date__isnull=False, due_date__lt=today,
                            status__in=('planned', 'in_progress', 'implemented'))
                    .select_related('owner', 'company'))
    for capa in overdue_capa.iterator(chunk_size=200):
        capa.status = 'overdue'
        capa.save(update_fields=['status', 'updated_at'])
        capa_flagged += 1
        if capa.owner_id:
            link = f"project-management/quality-planning/capa/{capa.pk}?company_id={capa.company_id}"
            dispatch_notification(
                recipient_employee=capa.owner, title=f"CAPA overdue: {capa.capa_ref}",
                body=f"CAPA {capa.capa_ref} is overdue (due {capa.due_date}).",
                category='escalation', link=link, content_object=capa)
            capa_notified += 1

    overdue_defects = (Defect.objects
                       .filter(due_date__isnull=False, due_date__lt=today,
                               status__in=defect_state.OPEN_STATUSES, assigned_to__isnull=False)
                       .select_related('assigned_to', 'company'))
    for defect in overdue_defects.iterator(chunk_size=200):
        link = f"project-management/quality-planning/defects/{defect.pk}?company_id={defect.company_id}"
        dispatch_notification(
            recipient_employee=defect.assigned_to, title=f"Defect overdue: {defect.defect_ref}",
            body=f"Defect {defect.defect_ref} is overdue (due {defect.due_date}).",
            category='escalation', link=link, content_object=defect)
        defect_notified += 1

    return {'capa_flagged': capa_flagged, 'capa_notified': capa_notified,
            'defects_notified': defect_notified}


# ───────────────────────── Phase 8 — Dashboard ─────────────────────────
@shared_task(bind=True)
def refresh_dashboard_snapshot_task(self, scope_level, scope_ref, as_of=None):
    """
    Recompute one scope's ``DashboardKPISnapshot`` (project/program/portfolio).
    Request-free (system context) — assembly reuses ``DashboardUtils`` without audit.
    Enqueued targeted by ``enqueue_refresh`` and by the scheduled full refresh.
    """
    from project_management.models import Project
    from .models import Program, Portfolio
    from .dashboard_feature.utils import DashboardUtils

    today = date.fromisoformat(as_of) if as_of else now().date()
    utils = DashboardUtils(None)
    try:
        if scope_level == 'project':
            project = Project.objects.filter(project_code=scope_ref).first()
            if not project:
                return {'skipped': f"project {scope_ref} not found"}
            snap = utils.assemble_project(project, as_of=today, source='celery')
        elif scope_level == 'program':
            program = Program.objects.filter(pk=scope_ref).first()
            if not program:
                return {'skipped': f"program {scope_ref} not found"}
            snap = utils.assemble_program(program, as_of=today, source='celery')
        elif scope_level == 'portfolio':
            portfolio = Portfolio.objects.filter(pk=scope_ref).first()
            if not portfolio:
                return {'skipped': f"portfolio {scope_ref} not found"}
            snap = utils.assemble_portfolio(portfolio, as_of=today, source='celery')
        else:
            return {'skipped': f"unsupported scope_level {scope_level}"}
        return {'scope_level': scope_level, 'scope_ref': scope_ref,
                'health': snap.health, 'as_of': str(today)}
    except Exception as e:  # pragma: no cover - defensive
        logger.error(f"Dashboard refresh failed for {scope_level}:{scope_ref}: {e}", exc_info=True)
        return {'failed': f"{scope_level}:{scope_ref}", 'error': str(e)[:500]}


@shared_task(bind=True)
def dashboard_full_refresh_task(self, company_id=None, as_of=None):
    """
    Scheduled full refresh: assemble every active project, then its programs and
    portfolios, per company. Wire to ``django_celery_beat`` at the desired cadence.
    """
    from snapshot.models import CompanyModelSnapShot
    from project_management.models import Project
    from .models import Program, Portfolio
    from .dashboard_feature.utils import DashboardUtils

    today = date.fromisoformat(as_of) if as_of else now().date()
    utils = DashboardUtils(None)
    companies = (CompanyModelSnapShot.objects.filter(pk=company_id) if company_id
                 else CompanyModelSnapShot.objects.all())

    projects = programs = portfolios = 0
    for company in companies.iterator(chunk_size=50):
        for project in Project.objects.filter(project_type__company=company).iterator(chunk_size=200):
            try:
                utils.assemble_project(project, as_of=today, source='celery')
                projects += 1
            except Exception as e:  # pragma: no cover
                logger.warning(f"Full refresh skipped project {project.pk}: {e}")
        for program in Program.objects.filter(company=company).iterator(chunk_size=200):
            try:
                utils.assemble_program(program, as_of=today, source='celery')
                programs += 1
            except Exception as e:  # pragma: no cover
                logger.warning(f"Full refresh skipped program {program.pk}: {e}")
        for portfolio in Portfolio.objects.filter(company=company).iterator(chunk_size=200):
            try:
                utils.assemble_portfolio(portfolio, as_of=today, source='celery')
                portfolios += 1
            except Exception as e:  # pragma: no cover
                logger.warning(f"Full refresh skipped portfolio {portfolio.pk}: {e}")
    logger.info("dashboard_full_refresh_task: %s projects, %s programs, %s portfolios @ %s",
                projects, programs, portfolios, today)
    return {'projects': projects, 'programs': programs, 'portfolios': portfolios, 'as_of': str(today)}


# ───────────────────────── Phase 9 — Reporting ─────────────────────────
def _materialise_report_snapshot(snap):
    """
    Run a snapshot's provider request-free and write done/failed onto it. Shared by
    the async run + the scheduled run. Company scope comes from the snapshot;
    ``request`` is None — providers must not require it. Returns the snapshot.
    """
    import time
    from .report_feature import report_registry

    snap.status = 'running'
    snap.save(update_fields=['status'])
    started = time.monotonic()
    spec = report_registry.get_spec(snap.report_definition.code)
    try:
        if spec is None or spec.provider is None:
            raise ValueError(f"No provider registered for '{snap.report_definition.code}'.")
        user_companies = [snap.company] if snap.company_id else []
        payload = spec.provider(snap.params or {}, user_companies, None) or {}
        snap.result_json = payload
        snap.row_count = len(payload.get('rows') or [])
        snap.status = 'done'
        snap.error = None
    except Exception as e:
        logger.error(f"ReportSnapshot {snap.pk} failed: {e}", exc_info=True)
        snap.status = 'failed'
        snap.error = str(e)[:2000]
    snap.duration_ms = int((time.monotonic() - started) * 1000)
    snap.save()
    return snap


@shared_task(bind=True, max_retries=1)
def run_report_async(self, snapshot_id):
    """
    Materialise a queued ``ReportSnapshot`` on a worker (heavy reports). Sets
    running → done/failed; the client polls get-snapshot.
    """
    from .models import ReportSnapshot

    snap = (ReportSnapshot.objects.select_related('report_definition', 'company')
            .filter(pk=snapshot_id).first())
    if not snap:
        logger.warning(f"ReportSnapshot {snapshot_id} not found.")
        return None
    if snap.status not in ('queued', 'failed'):
        return {'skipped': f"snapshot {snapshot_id} status={snap.status}"}

    _materialise_report_snapshot(snap)
    return {'snapshot_id': str(snap.id), 'status': snap.status, 'row_count': snap.row_count}


@shared_task(bind=True)
def run_scheduled_report(self, schedule_id):
    """
    Beat entry point for a ``ReportSchedule``: materialise a snapshot
    (``triggered_by='schedule'``), render the schedule's ``delivery_format`` (logged
    as an export), and notify the recipient employees (best-effort HRM). Stamps
    ``last_run_at``/``next_run_at``. Skips inactive schedules.
    """
    from django.utils.timezone import now, localdate
    from snapshot.models import EmployeeModelSnapshot
    from .models import ReportSchedule, ReportSnapshot, ReportExportLog
    from .report_feature import exporters, scheduling
    from .stakeholder_feature.notify import dispatch_notification

    schedule = (ReportSchedule.objects.select_related('report_definition', 'company', 'created_by')
                .filter(pk=schedule_id).first())
    if not schedule:
        logger.warning(f"ReportSchedule {schedule_id} not found.")
        return None
    if not schedule.is_active:
        return {'skipped': f"schedule {schedule_id} inactive"}

    snap = ReportSnapshot.objects.create(
        report_definition=schedule.report_definition, params=schedule.params or {},
        scope_ref=(schedule.params or {}).get('scope_ref') or (schedule.params or {}).get('scope'),
        company=schedule.company, generated_by=schedule.created_by,
        as_of_date=localdate(), status='queued', triggered_by='schedule')
    _materialise_report_snapshot(snap)

    delivered = 0
    if snap.status == 'done':
        fmt = schedule.delivery_format
        try:
            exporters.export(snap.result_json or {}, fmt)  # render to validate the format is producible
            ReportExportLog.objects.create(report_snapshot=snap, exported_by=schedule.created_by,
                                            format=fmt)
        except Exception as e:  # pragma: no cover - rendering is best-effort for delivery
            logger.warning(f"Scheduled render failed for {schedule_id} ({fmt}): {e}")
        link = f"project-management/reports/{snap.id}/get-snapshot?export_format={fmt}"
        for ref in (schedule.recipients or []):
            employee = EmployeeModelSnapshot.objects.filter(employee_id=ref).first()
            if not employee:
                continue  # email-only recipients are out of scope for the in-app/HRM channel
            dispatch_notification(
                recipient_employee=employee,
                title=f"Report ready: {schedule.report_definition.title}",
                body=f"Scheduled report '{schedule.name}' ({fmt.upper()}) generated on {snap.as_of_date}.",
                category='system', link=link, content_object=snap)
            delivered += 1

    schedule.last_run_at = now()
    schedule.next_run_at = scheduling.next_run_estimate(schedule)
    schedule.save(update_fields=['last_run_at', 'next_run_at', 'updated_at'])
    return {'schedule_id': str(schedule.id), 'snapshot_id': str(snap.id),
            'status': snap.status, 'delivered': delivered}


# ───────────────────────── Phase 10 — AI Forecast Engine ─────────────────────────
@shared_task(bind=True, max_retries=1)
def build_features_task(self, feature_set_code, scope_ref, as_of=None):
    """
    Auto-collect a ``FeatureVector`` for one feature set + scope from already-
    materialised module facts (request-free; the user never enters feature data).
    Idempotent on ``(feature_set, scope_ref, as_of_date)``.
    """
    from .models import FeatureSet
    from .ai_feature.feature_builder import FeatureBuilder

    feature_set = FeatureSet.objects.filter(code=feature_set_code).first()
    if not feature_set:
        logger.warning(f"FeatureSet '{feature_set_code}' not found.")
        return {'skipped': f"feature_set {feature_set_code} not found"}
    if not feature_set.is_active:
        return {'skipped': f"feature_set {feature_set_code} inactive"}

    on = date.fromisoformat(as_of) if as_of else now().date()
    try:
        vector = FeatureBuilder(feature_set).build(scope_ref, as_of=on)
    except Exception as e:  # pragma: no cover - defensive: never crash the worker
        logger.error(f"build_features_task failed for {feature_set_code}:{scope_ref}: {e}",
                     exc_info=True)
        return {'failed': f"{feature_set_code}:{scope_ref}", 'error': str(e)[:500]}
    coverage = (vector.features or {}).get('_coverage', {})
    return {'feature_vector_id': str(vector.id), 'feature_set': feature_set_code,
            'scope_ref': scope_ref, 'as_of': str(on),
            'coverage_pct': coverage.get('coverage_pct')}


@shared_task(bind=True)
def build_features_for_active_sets_task(self, scope_refs=None, as_of=None):
    """
    Scheduled batch feature build: for every active ``FeatureSet`` rebuild the given
    scopes (``scope_refs`` list). Wire to ``django_celery_beat`` at the desired
    cadence; scope discovery per company is layered on in a later chunk.
    """
    from .models import FeatureSet

    on = date.fromisoformat(as_of) if as_of else now().date()
    built = 0
    for fs in FeatureSet.objects.filter(is_active=True).iterator(chunk_size=100):
        for scope_ref in (scope_refs or []):
            build_features_task.apply(args=[fs.code, scope_ref, on.isoformat()])
            built += 1
    return {'feature_builds': built, 'as_of': str(on)}


@shared_task(bind=True, max_retries=1)
def predict_task(self, target, scope_ref, scope_level='project', company_id=None, as_of=None):
    """
    Produce + persist one ``Prediction`` (request-free). Resolves the active strategy,
    auto-collects the feature vector, runs the strategy, and supersedes the prior
    active prediction. Evaluates alert rules afterwards (Chunk 5 wires the eval).
    """
    from snapshot.models import CompanyModelSnapShot
    from .ai_feature.prediction_utils import PredictionUtils

    on = date.fromisoformat(as_of) if as_of else now().date()
    company = CompanyModelSnapShot.objects.filter(pk=company_id).first() if company_id else None
    try:
        prediction = PredictionUtils(None).run_prediction(
            target, scope_ref, scope_level=scope_level, company=company, as_of=on)
    except Exception as e:  # pragma: no cover - defensive: never crash the worker
        logger.error(f"predict_task failed for {target}:{scope_ref}: {e}", exc_info=True)
        return {'failed': f"{target}:{scope_ref}", 'error': str(e)[:500]}

    # Chunk 5 hook: evaluate alert rules against the fresh prediction.
    try:
        from .tasks import evaluate_rules_task  # self-import; present from Chunk 5
        transaction.on_commit(lambda: evaluate_rules_task.delay(str(prediction.id)))
    except (ImportError, AttributeError):  # pragma: no cover - Chunk 5 not present yet
        pass

    return {'prediction_id': str(prediction.id), 'target': target, 'scope_ref': scope_ref,
            'confidence': str(prediction.confidence), 'as_of': str(on)}


@shared_task(bind=True)
def evaluate_rules_task(self, prediction_id):
    """
    Evaluate active AIAlertRules against a fresh prediction → early-warning Insights +
    HRM notifications (deduped per scope/target/day). Request-free; never raises.
    """
    from .models import Prediction
    from .ai_feature.insight_utils import InsightUtils

    prediction = (Prediction.objects.select_related('company', 'model_registry')
                  .filter(pk=prediction_id).first())
    if not prediction:
        logger.warning(f"Prediction {prediction_id} not found for rule eval.")
        return {'skipped': f"prediction {prediction_id} not found"}
    created = InsightUtils(None).evaluate_rules(prediction)
    return {'prediction_id': str(prediction_id), 'insights_created': len(created)}


@shared_task(bind=True)
def evaluate_accuracy_task(self, as_of=None):
    """
    Backtest predictions whose feeding FeatureVector now carries a ``label`` (actual)
    and have no accuracy row yet → persist PredictionAccuracy + refresh registry
    metrics + drift check. Request-free; best-effort. Wire to django_celery_beat.
    """
    from .models import Prediction, PredictionAccuracy
    from .ai_feature.accuracy_utils import AccuracyUtils

    utils = AccuracyUtils(None)
    evaluated = 0
    pending = (Prediction.objects
               .filter(inputs_ref__label__isnull=False)
               .exclude(accuracy_records__isnull=False)
               .select_related('inputs_ref', 'model_registry')
               .iterator(chunk_size=200))
    for prediction in pending:
        try:
            if utils.record_for_prediction(prediction):
                evaluated += 1
        except Exception as e:  # pragma: no cover - defensive
            logger.warning(f"Accuracy eval failed for prediction {prediction.pk}: {e}")
    return {'evaluated': evaluated}


@shared_task(bind=True)
def batch_predict_task(self, scope_refs=None, scope_level='project', company_id=None, as_of=None):
    """
    Scheduled batch prediction: run every target for the given scopes. Wire to
    ``django_celery_beat``. Targets come from the active global ForecastModelRegistry.
    """
    from .models import ForecastModelRegistry

    on = date.fromisoformat(as_of) if as_of else now().date()
    targets = list(ForecastModelRegistry.objects.filter(is_active=True)
                   .values_list('target', flat=True).distinct())
    runs = 0
    for scope_ref in (scope_refs or []):
        for target in targets:
            predict_task.apply(args=[target, scope_ref, scope_level, company_id, on.isoformat()])
            runs += 1
    return {'prediction_runs': runs, 'targets': len(targets), 'as_of': str(on)}
