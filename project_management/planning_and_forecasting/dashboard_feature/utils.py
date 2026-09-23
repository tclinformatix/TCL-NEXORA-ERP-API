"""
Phase 8 · Part 1 — Dashboard service layer (foundation).

Holds the shared request/company plumbing for the dashboard feature and the
``KPIThresholdConfig`` CRUD (per-company RAG thresholds). KPI assembly, rollup,
cockpits, configurable dashboards and refresh tasks arrive in later parts.

Feature slug ``pf-dashboard``.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from audit.mixins import AuditLogMixin
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project

from ..models import (
    KPIThresholdConfig, DashboardKPISnapshot, DashboardDefinition, DashboardWidget,
    Portfolio, Program, ProgramProject, ProjectStrategicAlignment,
    ProjectSchedule, Milestone, ProjectBudget, BudgetVariance,
    ResourceAssignment, ResourceUtilisationFact, Risk, Issue,
    QualityKPISnapshot,
)
from ..common import build_object_history
from ..common import assert_project_in_scope, user_locations_for
from ..engine_core.dashboard.assemble import build_kpi_bundle
from ..engine_core.dashboard.health import compute_health
from ..engine_core.dashboard.rollup import rollup
from ..engine_core.risk_scoring.analytics import total_exposure, top_risks, risk_trend
from ..serializers.dashboard_serializer import (
    KPIThresholdConfigSerializer, KPIThresholdConfigWriteSerializer,
    DashboardKPISnapshotSerializer,
    DashboardDefinitionListSerializer, DashboardDefinitionDetailSerializer,
    DashboardDefinitionWriteSerializer, DashboardWidgetSerializer, DashboardWidgetWriteSerializer,
)

import csv
import io
import logging
logger = logging.getLogger(__name__)

RISK_OPEN_STATUSES = ('identified', 'assessed', 'planned', 'in_treatment', 'occurred')
ISSUE_OPEN_STATUSES = ('open', 'in_progress', 'escalated')


def _dec(value):
    """JSON-safe decimal → str (None passes through)."""
    return None if value is None else str(value)


def _isodate(value):
    return value.isoformat() if value else None


class _BaseDashboardUtils:
    """Shared request/company plumbing + audit helpers (mirrors _BaseQualityUtils)."""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        if request is not None:
            self.user_company, self.user_companies = UserAccessServiceUtils(request).get_user_company()
        else:
            # System/Celery context — no acting user; reads are caller-scoped explicitly.
            self.user_company, self.user_companies = None, []

    @property
    def _user_locations(self):
        """Caller's locations, resolved once per utils instance (None = system context)."""
        if not hasattr(self, '_user_locations_cache'):
            self._user_locations_cache = user_locations_for(self.request)
        return self._user_locations_cache

    def _log(self, action, instance, **kwargs):
        if self.request is None:
            return  # audit needs a request to resolve the acting user; skip in system context
        self.audit_logger.log_action(request=self.request, action=action, instance=instance, **kwargs)

    def _changes(self, old, new):
        return self.audit_logger._get_changes(old_data=old, new_data=new)

    def _current_employee(self):
        emp_id = getattr(self.request.user, 'employee_id', None)
        if not emp_id:
            return None
        return EmployeeModelSnapshot.objects.filter(employee_id=emp_id).first()

    def _require_company(self, company_id):
        if not company_id:
            raise ValidationError("Company ID is required")
        SystemManager._check_user_company_permission(self.user_companies, company_id)

    def _resolve_company(self, company_id):
        self._require_company(company_id)
        company = CompanyModelSnapShot.objects.filter(pk=company_id).first()
        if not company:
            raise ValidationError(f"Company {company_id} not found.")
        return company

    @staticmethod
    def _project_company(project):
        return getattr(getattr(project, 'project_type', None), 'company', None)

    def _resolve_project(self, ref):
        project = (Project.objects.select_related('project_type__company')
                   .filter(Q(pk=ref) | Q(project_code=ref)).first())
        if not project:
            raise ValidationError(f"Project {ref} not found.")
        return assert_project_in_scope(project, self.user_companies, self._user_locations)

    @staticmethod
    def build_thresholds_map(company):
        """
        Build {metric_code: {green_max, amber_max, direction}} for a company from
        ``KPIThresholdConfig`` (prefer ``is_default`` rows). Consumed by the health
        engine; falls through to engine DEFAULT_THRESHOLDS for any unmapped metric.
        """
        thresholds = {}
        rows = (KPIThresholdConfig.objects.filter(company=company)
                .order_by('metric_code', '-is_default'))
        for row in rows:
            # First row per metric wins (is_default sorted first).
            if row.metric_code in thresholds:
                continue
            thresholds[row.metric_code] = {
                'green_max': row.green_max,
                'amber_max': row.amber_max,
                'direction': row.direction,
            }
        return thresholds


class KPIThresholdConfigUtils(_BaseDashboardUtils):
    """Per-company RAG threshold CRUD."""

    def _get(self, threshold_id):
        obj = KPIThresholdConfig.objects.filter(
            pk=threshold_id, company__in=self.user_companies).first()
        if not obj:
            raise KPIThresholdConfig.DoesNotExist(f"Threshold config {threshold_id} not found.")
        return obj

    def fetch(self):
        qs = KPIThresholdConfig.objects.select_related('company').filter(company__in=self.user_companies)
        params = self.request.query_params
        company_id = params.get('company_id')
        if company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        metric = params.get('metric_code')
        if metric:
            qs = qs.filter(metric_code=metric)
        applies_to = params.get('applies_to')
        if applies_to:
            qs = qs.filter(applies_to=applies_to)
        search = params.get('search')
        if search:
            qs = qs.filter(Q(metric_code__icontains=search.strip()) |
                           Q(description__icontains=search.strip()))
        qs = qs.order_by('company', 'metric_code')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(KPIThresholdConfigSerializer(page, many=True).data)

    def get(self, threshold_id):
        return KPIThresholdConfigSerializer(self._get(threshold_id)).data

    def _unset_other_defaults(self, company, metric_code, exclude_pk=None):
        qs = KPIThresholdConfig.objects.filter(
            company=company, metric_code=metric_code, is_default=True)
        if exclude_pk:
            qs = qs.exclude(pk=exclude_pk)
        qs.update(is_default=False)

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload.get('company') or payload.get('company_id'))
        serializer = KPIThresholdConfigWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        if serializer.validated_data.get('is_default'):
            self._unset_other_defaults(company, serializer.validated_data['metric_code'])
        obj = serializer.save(company=company, created_by=self._current_employee())
        self._log('CREATE', obj, operation=f"KPI threshold {obj.metric_code} created")
        return KPIThresholdConfigSerializer(obj).data

    @transaction.atomic
    def update(self, threshold_id, payload):
        obj = self._get(threshold_id)
        old = self.audit_logger._get_instance_data(obj)
        serializer = KPIThresholdConfigWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        if serializer.validated_data.get('is_default'):
            self._unset_other_defaults(obj.company, obj.metric_code, exclude_pk=obj.pk)
        obj = serializer.save()
        new = self.audit_logger._get_instance_data(obj)
        self._log('UPDATE', obj, changes=self._changes(old, new),
                  operation=f"KPI threshold {obj.metric_code} updated")
        return KPIThresholdConfigSerializer(obj).data

    @transaction.atomic
    def delete(self, threshold_id):
        obj = self._get(threshold_id)
        ref = obj.metric_code
        self._log('DELETE', obj, operation=f"KPI threshold {ref} deleted")
        obj.delete()
        return {'message': f"Threshold config '{ref}' deleted."}

    def history(self, threshold_id):
        obj = self._get(threshold_id)
        return build_object_history(obj, {'id': str(obj.id), 'metric_code': obj.metric_code})


# ===================== Dashboard KPI assembly + read =====================
# Freshness window: a snapshot older than this (vs computed_at) is flagged is_stale.
STALE_AFTER_HOURS = 24


class DashboardUtils(_BaseDashboardUtils):
    """
    Assembles the per-scope KPI bundle from Phases 1-7 materialised facts/query
    services (aggregation, not duplication), rags it via the health engine, and
    persists/serves ``DashboardKPISnapshot`` rows. Part 2 covers the **project**
    scope + the cache-first read endpoints; program/portfolio rollup arrives next.
    """

    # ---------------- per-domain section readers (defensive: never raise) ----------------
    def _primary_schedule(self, project):
        schedules = list(project.schedules.all())
        if not schedules:
            return None, []
        active = next((s for s in schedules if s.status == 'active'), None)
        primary = active or sorted(schedules, key=lambda s: (s.version or 0), reverse=True)[0]
        return primary, schedules

    def _schedule_section(self, project):
        try:
            primary, schedules = self._primary_schedule(project)
            if not primary:
                return {}
            snap = primary.forecasts.order_by('-snapshot_date').first()
            analysis = primary.analyses.order_by('-as_of_date').first()
            milestones = Milestone.objects.filter(schedule__in=schedules)
            hit = milestones.filter(status='achieved').count()
            missed = milestones.filter(status='missed').count()
            due = milestones.filter(status__in=('upcoming', 'at_risk')).count()
            forecast_finish = (snap.forecasted_end_date if snap and snap.forecasted_end_date
                               else (analysis.project_finish_date if analysis else None))
            slip = None
            if forecast_finish and primary.planning_end_date:
                slip = (forecast_finish - primary.planning_end_date).days
            return {
                'spi': _dec(snap.schedule_performance_index) if snap else (
                    _dec(analysis.spi) if analysis else None),
                'sv_days': snap.schedule_variance_days if snap else None,
                'pct_complete_actual': _dec(snap.overall_progress_percentage) if snap else (
                    _dec(analysis.overall_progress) if analysis else None),
                'milestones_due': due, 'milestones_hit': hit, 'milestones_missed': missed,
                'slip_days': slip,
                'critical_path_len': analysis.critical_path_length_days if analysis else None,
                'forecast_finish': _isodate(forecast_finish),
                'velocity': _dec(snap.velocity) if snap else None,
            }
        except Exception as e:  # pragma: no cover - defensive aggregation
            logger.warning(f"Dashboard schedule section failed for {project.pk}: {e}")
            return {}

    def _budget_and_version(self, project):
        budget = (project.budgets.filter(status='active').order_by('-created_at').first()
                  or project.budgets.order_by('-created_at').first())
        if not budget:
            return None, None
        version = (budget.versions.filter(is_baseline=True).first()
                   or budget.versions.filter(is_current=True).first()
                   or budget.versions.order_by('-version_no').first())
        return budget, version

    def _cost_section(self, project):
        try:
            budget, version = self._budget_and_version(project)
            if not version:
                return {}
            bac = version.total_planned_cost
            total_var = (BudgetVariance.objects.filter(
                version=version, cost_type__isnull=True, cost_center__isnull=True)
                .order_by('-as_of_date').first())
            rolling = budget.rolling_forecasts.order_by('-as_of_date').first()
            actual = total_var.actual_base if total_var else None
            eac = rolling.eac_base if rolling else None
            bva = None
            if bac and actual is not None and bac != 0:
                bva = str(round((actual / bac) * 100, 2))
            vac = None
            if bac is not None and eac is not None:
                vac = _dec(bac - eac)
            return {
                'cpi': _dec(rolling.cpi) if rolling else None,
                'cv': _dec(total_var.variance_base) if total_var else None,
                'bac': _dec(bac),
                'eac': _dec(eac), 'etc': _dec(rolling.etc_base) if rolling else None,
                'vac': vac, 'budget_vs_actual_pct': bva,
                'forecast_cost': _dec(eac),
            }
        except Exception as e:  # pragma: no cover
            logger.warning(f"Dashboard cost section failed for {project.pk}: {e}")
            return {}

    def _cash_section(self, project):
        try:
            budget, _version = self._budget_and_version(project)
            if not budget:
                return {}
            plan = budget.cashflow_plans.order_by('-created_at').first()
            if not plan:
                return {}
            buckets = list(plan.buckets.order_by('bucket_date'))
            if not buckets:
                return {}
            inflow = sum((b.inflow_amount for b in buckets), buckets[0].inflow_amount * 0)
            outflow = sum((b.outflow_amount for b in buckets), buckets[0].outflow_amount * 0)
            return {
                'planned_inflow': _dec(inflow), 'planned_outflow': _dec(outflow),
                'net': _dec(inflow - outflow),
                'cumulative': _dec(buckets[-1].cumulative_amount),
            }
        except Exception as e:  # pragma: no cover
            logger.warning(f"Dashboard cash section failed for {project.pk}: {e}")
            return {}

    def _resource_section(self, project):
        try:
            resource_ids = (ResourceAssignment.objects
                            .filter(task__schedule__project=project, resource__isnull=False)
                            .values_list('resource_id', flat=True).distinct())
            resource_ids = list(resource_ids)
            if not resource_ids:
                return {}
            utils_pcts = []
            for rid in resource_ids:
                fact = (ResourceUtilisationFact.objects.filter(resource_id=rid)
                        .order_by('-period_date').first())
                if fact:
                    utils_pcts.append(fact.utilisation_pct)
            if not utils_pcts:
                return {'overallocation_count': 0}
            avg = sum(utils_pcts) / len(utils_pcts)
            over = sum(1 for u in utils_pcts if u > 100)
            bench = sum(1 for u in utils_pcts if u < 50)
            return {
                'avg_utilisation': str(round(avg, 2)),
                'overallocation_count': over,
                'bench_pct': str(round((bench / len(utils_pcts)) * 100, 2)),
            }
        except Exception as e:  # pragma: no cover
            logger.warning(f"Dashboard resource section failed for {project.pk}: {e}")
            return {}

    def _risk_section(self, project):
        try:
            risks = list(Risk.objects.filter(project=project, status__in=RISK_OPEN_STATUSES))
            exposure = total_exposure(risks)
            high_critical = sum(1 for r in risks if r.priority in ('high', 'critical'))
            open_issues = Issue.objects.filter(
                project=project, status__in=ISSUE_OPEN_STATUSES).count()
            return {
                'open_risk_exposure': exposure['score_exposure'],
                'high_critical_count': high_critical,
                'top_risks': top_risks(risks, 5),
                'risk_trend': risk_trend(risks),
                'open_issues': open_issues,
            }
        except Exception as e:  # pragma: no cover
            logger.warning(f"Dashboard risk section failed for {project.pk}: {e}")
            return {}

    def _quality_section(self, project, company):
        try:
            snap = (QualityKPISnapshot.objects.filter(company=company, project=project)
                    .order_by('-as_of_date').first()
                    or QualityKPISnapshot.objects.filter(company=company, project__isnull=True)
                    .order_by('-as_of_date').first())
            if not snap:
                return {}
            return {
                'open_defects': snap.open_defects, 'critical_defects': snap.critical_defects,
                'ncr_open': snap.ncr_count,
                'ncr_closure_rate': _dec(snap.ncr_closure_rate),
                'capa_closure_rate': _dec(snap.capa_closure_rate),
                'first_pass_yield': _dec(snap.first_pass_yield),
                'rework_pct': _dec(snap.rework_pct),
            }
        except Exception as e:  # pragma: no cover
            logger.warning(f"Dashboard quality section failed for {project.pk}: {e}")
            return {}

    # ---------------- assembly + persistence ----------------
    @transaction.atomic
    def assemble_project(self, project, as_of=None, source='manual'):
        """Read facts → bundle → health → persist a project DashboardKPISnapshot (idempotent)."""
        company = self._project_company(project)
        if not company:
            raise ValidationError(f"Project {project.pk} has no resolvable company.")
        as_of = as_of or timezone.localdate()

        primary, _schedules = self._primary_schedule(project)
        budget, version = self._budget_and_version(project)
        parts = {
            'schedule': self._schedule_section(project),
            'cost': self._cost_section(project),
            'cash': self._cash_section(project),
            'resource': self._resource_section(project),
            'risk': self._risk_section(project),
            'quality': self._quality_section(project, company),
        }
        bundle = build_kpi_bundle(parts)
        thresholds = self.build_thresholds_map(company)
        health, breakdown = compute_health(bundle, thresholds)
        bundle['portfolio']['composite_health'] = health

        source_versions = {
            'schedule_id': str(primary.id) if primary else None,
            'budget_version_id': str(version.id) if version else None,
            'as_of': as_of.isoformat(),
            'source': source,
        }
        snapshot, _created = DashboardKPISnapshot.objects.update_or_create(
            scope_level='project', scope_ref=project.project_code, as_of_date=as_of,
            defaults={'company': company, 'kpis': bundle, 'health': health,
                      'health_breakdown': breakdown, 'source_versions': source_versions},
        )
        self._log('GENERATE', snapshot, operation="Dashboard project snapshot computed",
                  additional_context={'event': 'dashboard_snapshot', 'scope_level': 'project',
                                      'scope_ref': project.project_code, 'as_of': as_of.isoformat()})
        return snapshot

    # ---------------- program / portfolio roll-up ----------------
    @staticmethod
    def _program_projects(program):
        """Projects under a program (via ProgramProject link OR planning profile), de-duped."""
        by_link = Project.objects.filter(program_links__program=program)
        by_profile = Project.objects.filter(planning_profile__program=program)
        seen, projects = set(), []
        for p in list(by_link) + list(by_profile):
            if p.project_code not in seen:
                seen.add(p.project_code)
                projects.append(p)
        return projects

    def _child_snapshot_for_project(self, project, as_of):
        snap = (DashboardKPISnapshot.objects
                .filter(scope_level='project', scope_ref=project.project_code)
                .order_by('-as_of_date', '-computed_at').first())
        if not snap:
            snap = self.assemble_project(project, as_of=as_of)
        return snap

    @staticmethod
    def _portfolio_extras(child_snaps, projects):
        """on_time/on_budget/strategic-alignment + project_count_by_health from children."""
        counts = {'green': 0, 'amber': 0, 'red': 0}
        # Only green is on time. Amber is the RAG for "at risk", and counting it
        # as a success put "100% ON TIME" above a portfolio whose sole project
        # was amber on schedule and flagged At Risk on the same screen.
        #
        # A domain that was never assessed (None) is not a success either, so it
        # leaves the denominator rather than inflating the percentage: the
        # figure reads over the projects that actually carry a signal, and is
        # None when none of them do.
        on_time = on_budget = 0
        rated_schedule = rated_cost = 0
        for snap in child_snaps:
            counts[snap.health] = counts.get(snap.health, 0) + 1
            bd = snap.health_breakdown or {}
            schedule_rag, cost_rag = bd.get('schedule'), bd.get('cost')
            if schedule_rag is not None:
                rated_schedule += 1
                if schedule_rag == 'green':
                    on_time += 1
            if cost_rag is not None:
                rated_cost += 1
                if cost_rag == 'green':
                    on_budget += 1
        aligned = sum(
            1 for p in projects
            if ProjectStrategicAlignment.objects.filter(project=p).exists())
        n_proj = len(projects) or 1
        return {
            'project_count_by_health': counts,
            'on_time_pct': str(round((on_time / rated_schedule) * 100, 2)) if rated_schedule else None,
            'on_budget_pct': str(round((on_budget / rated_cost) * 100, 2)) if rated_cost else None,
            'strategic_alignment_pct': str(round((aligned / n_proj) * 100, 2)),
        }

    @transaction.atomic
    def assemble_program(self, program, as_of=None, source='manual'):
        """Roll up a program's project snapshots → a program DashboardKPISnapshot."""
        company = program.company
        as_of = as_of or timezone.localdate()
        projects = self._program_projects(program)
        child_snaps = [self._child_snapshot_for_project(p, as_of) for p in projects]
        bundle = rollup([s.kpis for s in child_snaps])
        thresholds = self.build_thresholds_map(company)
        health, breakdown = compute_health(bundle, thresholds)
        bundle['portfolio'].update(self._portfolio_extras(child_snaps, projects))
        bundle['portfolio']['composite_health'] = health
        source_versions = {'project_count': len(projects), 'as_of': as_of.isoformat(),
                           'source': source}
        snapshot, _ = DashboardKPISnapshot.objects.update_or_create(
            scope_level='program', scope_ref=str(program.id), as_of_date=as_of,
            defaults={'company': company, 'kpis': bundle, 'health': health,
                      'health_breakdown': breakdown, 'source_versions': source_versions})
        self._log('GENERATE', snapshot, operation="Dashboard program snapshot computed",
                  additional_context={'event': 'dashboard_snapshot', 'scope_level': 'program',
                                      'scope_ref': str(program.id), 'as_of': as_of.isoformat()})
        return snapshot

    @transaction.atomic
    def assemble_portfolio(self, portfolio, as_of=None, source='manual'):
        """Roll up a portfolio's program snapshots → a portfolio DashboardKPISnapshot."""
        company = portfolio.company
        as_of = as_of or timezone.localdate()
        programs = list(portfolio.programs.all())
        prog_snaps = [self.assemble_program(pr, as_of=as_of, source=source) for pr in programs]
        bundle = rollup([s.kpis for s in prog_snaps])
        thresholds = self.build_thresholds_map(company)
        health, breakdown = compute_health(bundle, thresholds)
        # portfolio-wide project rollup for the health-count grid
        all_projects, all_child_snaps = [], []
        for pr in programs:
            projs = self._program_projects(pr)
            all_projects.extend(projs)
            all_child_snaps.extend(self._child_snapshot_for_project(p, as_of) for p in projs)
        bundle['portfolio'].update(self._portfolio_extras(all_child_snaps, all_projects))
        bundle['portfolio']['composite_health'] = health
        source_versions = {'program_count': len(programs), 'project_count': len(all_projects),
                           'as_of': as_of.isoformat(), 'source': source}
        snapshot, _ = DashboardKPISnapshot.objects.update_or_create(
            scope_level='portfolio', scope_ref=str(portfolio.id), as_of_date=as_of,
            defaults={'company': company, 'kpis': bundle, 'health': health,
                      'health_breakdown': breakdown, 'source_versions': source_versions})
        self._log('GENERATE', snapshot, operation="Dashboard portfolio snapshot computed",
                  additional_context={'event': 'dashboard_snapshot', 'scope_level': 'portfolio',
                                      'scope_ref': str(portfolio.id), 'as_of': as_of.isoformat()})
        return snapshot

    # ---------------- cache-first reads ----------------
    @staticmethod
    def _is_stale(snapshot):
        if not snapshot or not snapshot.computed_at:
            return True
        age = timezone.now() - snapshot.computed_at
        return age.total_seconds() > STALE_AFTER_HOURS * 3600

    def _envelope(self, snapshot):
        return {
            'data': DashboardKPISnapshotSerializer(snapshot).data if snapshot else None,
            'computed_at': snapshot.computed_at.isoformat() if snapshot and snapshot.computed_at else None,
            'is_stale': self._is_stale(snapshot),
        }

    def _latest_snapshot(self, scope_level, scope_ref):
        return (DashboardKPISnapshot.objects
                .filter(scope_level=scope_level, scope_ref=scope_ref,
                        company__in=self.user_companies)
                .order_by('-as_of_date', '-computed_at').first())

    def project_health(self, project_ref, force_refresh=False):
        """Cache-first project cockpit; ``force_refresh`` recomputes the snapshot."""
        project = self._resolve_project(project_ref)
        if force_refresh:
            snapshot = self.assemble_project(project)
            return self._envelope(snapshot)
        snapshot = self._latest_snapshot('project', project.project_code)
        if not snapshot:
            snapshot = self.assemble_project(project)
        return self._envelope(snapshot)

    def kpis(self):
        """KPI bundle for any scope: ``?scope_level=&scope_ref=&as_of=`` (cache-first)."""
        params = self.request.query_params
        scope_level = params.get('scope_level', 'project')
        scope_ref = params.get('scope_ref')
        if not scope_ref:
            raise ValidationError("scope_ref is required.")
        if scope_level == 'project' and params.get('refresh') in ('true', '1', 'yes'):
            return self.project_health(scope_ref, force_refresh=True)
        snapshot = self._latest_snapshot(scope_level, scope_ref)
        if not snapshot and scope_level == 'project':
            snapshot = self.assemble_project(self._resolve_project(scope_ref))
        if not snapshot:
            raise ValidationError(
                f"No dashboard snapshot for {scope_level}:{scope_ref}. Trigger a refresh first.")
        return self._envelope(snapshot)

    def refresh_scope(self):
        """Manual recompute of a scope's snapshot (perm-gated). Returns the envelope."""
        params = self.request.query_params
        scope_level = params.get('scope_level', 'project')
        scope_ref = params.get('scope_ref') or params.get('scope')
        if not scope_ref:
            raise ValidationError("scope_ref is required.")
        snap = self._scope_snapshot(scope_level, scope_ref, force=True)
        return self._envelope(snap)

    def _resolve_program(self, program_id):
        program = (Program.objects.select_related('company')
                   .filter(pk=program_id, company__in=self.user_companies).first())
        if not program:
            raise ValidationError(f"Program {program_id} not found.")
        return program

    def _resolve_portfolio(self, portfolio_id):
        portfolio = (Portfolio.objects.select_related('company')
                     .filter(pk=portfolio_id, company__in=self.user_companies).first())
        if not portfolio:
            raise ValidationError(f"Portfolio {portfolio_id} not found.")
        return portfolio

    def program_health(self, program_id, force_refresh=False):
        program = self._resolve_program(program_id)
        if force_refresh:
            return self._envelope(self.assemble_program(program))
        snapshot = self._latest_snapshot('program', str(program.id))
        if not snapshot:
            snapshot = self.assemble_program(program)
        return self._envelope(snapshot)

    def portfolio_health(self):
        """Portfolio cockpit: rolled-up snapshot + a programs/projects RAG grid."""
        params = self.request.query_params
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError("company_id is required.")
        self._require_company(company_id)
        portfolio_id = params.get('portfolio') or params.get('scope_ref')
        force = params.get('refresh') in ('true', '1', 'yes')

        if portfolio_id:
            portfolio = self._resolve_portfolio(portfolio_id)
            snapshot = (None if force else self._latest_snapshot('portfolio', str(portfolio.id)))
            if not snapshot:
                snapshot = self.assemble_portfolio(portfolio)
            grid = self._portfolio_grid(portfolio)
            return {**self._envelope(snapshot), 'grid': grid}

        # No portfolio given → list every portfolio's latest health for the company.
        portfolios = (Portfolio.objects.filter(company__id=company_id)
                      .select_related('owner').prefetch_related('programs'))
        rows = []
        for pf in portfolios:
            snap = self._latest_snapshot('portfolio', str(pf.id)) or self.assemble_portfolio(pf)
            versions = snap.source_versions or {}
            rows.append({
                'portfolio_id': str(pf.id), 'name': pf.name,
                # The cockpit card renders code/status/owner; without them every
                # card read "Status: — / Unassigned" regardless of the data.
                'code': pf.code, 'status': pf.status,
                'owner_name': pf.owner.employee_full_name if pf.owner else None,
                'health': snap.health, 'as_of_date': snap.as_of_date.isoformat(),
                'health_breakdown': snap.health_breakdown or {},
                'rag': self._rag_counts(snap),
                'project_count': versions.get('project_count', 0),
                'program_count': versions.get('program_count', pf.programs.count()),
                'headline': self._headline_kpis(snap),
            })
        return {'company_id': str(company_id), 'portfolios': rows}

    @staticmethod
    def _headline_kpis(snapshot):
        """The few numbers a portfolio owner acts on, lifted out of the bundle."""
        kpis = snapshot.kpis or {}
        schedule = kpis.get('schedule') or {}
        cost = kpis.get('cost') or {}
        risk = kpis.get('risk') or {}
        quality = kpis.get('quality') or {}
        portfolio = kpis.get('portfolio') or {}
        return {
            'spi': schedule.get('spi'),
            'cpi': cost.get('cpi'),
            'bac': cost.get('bac'),
            'eac': cost.get('eac'),
            'vac': cost.get('vac'),
            'slip_days': schedule.get('slip_days'),
            'forecast_finish': schedule.get('forecast_finish'),
            'pct_complete': schedule.get('pct_complete_actual'),
            'milestones_due': schedule.get('milestones_due'),
            'milestones_hit': schedule.get('milestones_hit'),
            'open_issues': risk.get('open_issues'),
            'high_critical_risks': risk.get('high_critical_count'),
            'open_defects': quality.get('open_defects'),
            'on_time_pct': portfolio.get('on_time_pct'),
            'on_budget_pct': portfolio.get('on_budget_pct'),
        }

    @staticmethod
    def _rag_counts(snapshot):
        """
        Per-portfolio project RAG tally for the cockpit tiles.

        The cockpit derives every headline number (projects, on-track, at-risk)
        from this, so omitting it rendered a populated portfolio as all-zero.
        `project_count_by_health` is keyed by composite health; anything that is
        not green/amber/red lands in `unknown`, which is what the UI expects.
        """
        counts = ((snapshot.kpis or {}).get('portfolio') or {}).get('project_count_by_health') or {}
        rag = {'green': 0, 'amber': 0, 'red': 0, 'unknown': 0}
        for key, value in counts.items():
            rag['unknown' if key not in rag else key] += int(value or 0)
        return rag

    # ---------------- domain cockpits + widget drill-down (Part 4) ----------------
    # Each widget maps 1:1 to a slice of the canonical bundle so the same numbers
    # appear in dashboards and reports. value None = whole section.
    WIDGET_REGISTRY = {
        'portfolio_health': ('portfolio', None),
        'spi': ('schedule', ['spi', 'sv_days', 'forecast_finish']),
        'cpi': ('cost', ['cpi', 'cv']),
        'budget': ('cost', None),
        'cashflow': ('cash', None),
        'schedule': ('schedule', None),
        'milestones': ('schedule', ['milestones_due', 'milestones_hit', 'milestones_missed']),
        'risks': ('risk', None),
        'issues': ('risk', ['open_issues', 'overdue_responses']),
        'quality': ('quality', None),
        'resources': ('resource', None),
        'team_load': ('resource', ['team_load', 'avg_utilisation', 'overallocation_count', 'bench_pct']),
        'forecast_completion': ('schedule', ['forecast_finish', 'velocity', 'pct_complete_actual', 'slip_days']),
        'forecast_cost': ('cost', ['eac', 'etc', 'forecast_cost', 'vac']),
    }

    def _scope_params(self):
        """Resolve (scope_level, scope_ref) from the shared filter contract."""
        params = self.request.query_params
        scope_level = params.get('scope_level', 'project')
        scope_ref = params.get('scope_ref') or params.get('scope')
        if not scope_ref:
            raise ValidationError("scope (scope_ref) is required.")
        return scope_level, scope_ref

    def _scope_snapshot(self, scope_level, scope_ref, force=False):
        """Latest snapshot for a scope; assembles on-demand when absent (any level)."""
        if not force:
            snap = self._latest_snapshot(scope_level, scope_ref)
            if snap:
                return snap
        if scope_level == 'project':
            return self.assemble_project(self._resolve_project(scope_ref))
        if scope_level == 'program':
            return self.assemble_program(self._resolve_program(scope_ref))
        if scope_level == 'portfolio':
            return self.assemble_portfolio(self._resolve_portfolio(scope_ref))
        raise ValidationError(f"Unsupported scope_level '{scope_level}'.")

    def _cockpit(self, sections):
        """Return the requested bundle sections for the scope, freshness-tagged."""
        scope_level, scope_ref = self._scope_params()
        force = self.request.query_params.get('refresh') in ('true', '1', 'yes')
        snap = self._scope_snapshot(scope_level, scope_ref, force=force)
        kpis = snap.kpis or {}
        return {
            'scope_level': scope_level, 'scope_ref': scope_ref,
            'health': snap.health, 'health_breakdown': snap.health_breakdown,
            'kpis': {s: kpis.get(s, {}) for s in sections},
            'computed_at': snap.computed_at.isoformat() if snap.computed_at else None,
            'is_stale': self._is_stale(snap),
        }

    def cockpit_financial(self):
        return self._cockpit(['cost', 'cash'])

    def cockpit_risk_quality(self):
        return self._cockpit(['risk', 'quality'])

    def cockpit_resource_load(self):
        return self._cockpit(['resource'])

    def cockpit_forecast(self):
        return self._cockpit(['schedule', 'cost'])

    def widget(self, widget_code):
        """Single-widget drill-down target: a registry slice of the scope's bundle."""
        if widget_code not in self.WIDGET_REGISTRY:
            raise ValidationError(f"Unknown widget '{widget_code}'.")
        scope_level, scope_ref = self._scope_params()
        force = self.request.query_params.get('refresh') in ('true', '1', 'yes')
        snap = self._scope_snapshot(scope_level, scope_ref, force=force)
        section, keys = self.WIDGET_REGISTRY[widget_code]
        section_data = (snap.kpis or {}).get(section, {}) or {}
        data = section_data if keys is None else {k: section_data.get(k) for k in keys}
        return {
            'widget_code': widget_code, 'section': section,
            'scope_level': scope_level, 'scope_ref': scope_ref,
            'data': data,
            'computed_at': snap.computed_at.isoformat() if snap.computed_at else None,
            'is_stale': self._is_stale(snap),
        }

    # ---------------- export (Part 5) ----------------
    EXPORT_FORMATS = ('json', 'csv')

    def export(self):
        """Export the current cockpit snapshot as JSON or CSV; audit as DOWNLOAD.
        PDF/XLSX are deferred to the Phase 9 reporting generation layer."""
        params = self.request.query_params
        # NB: avoid the bare ``format`` param — DRF reserves it for content negotiation.
        fmt = (params.get('export_format') or params.get('fmt') or 'json').lower()
        if fmt in ('pdf', 'xlsx'):
            raise ValidationError(
                f"'{fmt}' export is provided by the Phase 9 reporting engine; "
                "dashboard export supports json/csv.")
        if fmt not in self.EXPORT_FORMATS:
            raise ValidationError("format must be one of json, csv.")
        scope_level, scope_ref = self._scope_params()
        snap = self._scope_snapshot(scope_level, scope_ref)

        self._log('DOWNLOAD', snap, operation="Dashboard exported",
                  additional_context={'event': 'dashboard_export', 'scope_level': scope_level,
                                      'scope_ref': scope_ref, 'format': fmt})
        filename = f"dashboard_{scope_level}_{scope_ref}_{snap.as_of_date}.{fmt}"
        if fmt == 'json':
            return {'format': 'json', 'filename': filename,
                    'content': DashboardKPISnapshotSerializer(snap).data}
        return {'format': 'csv', 'filename': filename, 'content': self._to_csv(snap)}

    @staticmethod
    def _to_csv(snap):
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(['section', 'metric', 'value'])
        for section, metrics in (snap.kpis or {}).items():
            if not isinstance(metrics, dict):
                continue
            for metric, value in metrics.items():
                if isinstance(value, (list, dict)):
                    continue  # skip nested (top_risks/risk_trend/counts) in flat CSV
                writer.writerow([section, metric, '' if value is None else value])
        return buf.getvalue()

    def _portfolio_grid(self, portfolio):
        programs, projects = [], []
        for pr in portfolio.programs.all():
            psnap = self._latest_snapshot('program', str(pr.id))
            programs.append({'program_id': str(pr.id), 'name': pr.name,
                             'health': psnap.health if psnap else None})
            for proj in self._program_projects(pr):
                snap = self._latest_snapshot('project', proj.project_code)
                projects.append({'project_code': proj.project_code, 'name': proj.project_name,
                                 'program_id': str(pr.id),
                                 'health': snap.health if snap else None})
        return {'programs': programs, 'projects': projects}


# ===================== Configurable dashboards (Part 5) =====================
class DashboardDefinitionUtils(_BaseDashboardUtils):
    """CRUD for configurable dashboard layouts + their widgets."""

    def _get(self, dashboard_id):
        obj = (DashboardDefinition.objects.select_related('company')
               .filter(pk=dashboard_id, company__in=self.user_companies).first())
        if not obj:
            raise DashboardDefinition.DoesNotExist(f"Dashboard {dashboard_id} not found.")
        return obj

    def fetch(self):
        qs = DashboardDefinition.objects.select_related('company').filter(company__in=self.user_companies)
        params = self.request.query_params
        company_id = params.get('company_id')
        if company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        audience = params.get('audience')
        if audience:
            qs = qs.filter(audience=audience)
        search = params.get('search')
        if search:
            qs = qs.filter(name__icontains=search.strip())
        qs = qs.order_by('company', 'name')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(DashboardDefinitionListSerializer(page, many=True).data)

    def get(self, dashboard_id):
        return DashboardDefinitionDetailSerializer(self._get(dashboard_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload.get('company') or payload.get('company_id'))
        serializer = DashboardDefinitionWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save(company=company, created_by=self._current_employee())
        self._log('CREATE', obj, operation=f"Dashboard '{obj.name}' created")
        return DashboardDefinitionDetailSerializer(obj).data

    @transaction.atomic
    def update(self, dashboard_id, payload):
        obj = self._get(dashboard_id)
        old = self.audit_logger._get_instance_data(obj)
        serializer = DashboardDefinitionWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save()
        new = self.audit_logger._get_instance_data(obj)
        self._log('UPDATE', obj, changes=self._changes(old, new),
                  operation=f"Dashboard '{obj.name}' updated")
        return DashboardDefinitionDetailSerializer(obj).data

    @transaction.atomic
    def delete(self, dashboard_id):
        obj = self._get(dashboard_id)
        if obj.is_system:
            raise ValidationError("System dashboards cannot be deleted.")
        name = obj.name
        self._log('DELETE', obj, operation=f"Dashboard '{name}' deleted")
        obj.delete()
        return {'message': f"Dashboard '{name}' deleted."}

    # ---- widgets (nested under a dashboard) ----
    def fetch_widgets(self, dashboard_id):
        dashboard = self._get(dashboard_id)
        widgets = dashboard.widgets.all().order_by('created_at')
        return DashboardWidgetSerializer(widgets, many=True).data

    @transaction.atomic
    def add_widget(self, dashboard_id, payload):
        dashboard = self._get(dashboard_id)
        serializer = DashboardWidgetWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        widget = serializer.save(dashboard=dashboard)
        self._log('UPDATE', dashboard, operation=f"Widget '{widget.widget_code}' added",
                  additional_context={'event': 'widget_added', 'widget_id': str(widget.id)})
        return DashboardWidgetSerializer(widget).data

    @transaction.atomic
    def update_widget(self, dashboard_id, widget_id, payload):
        dashboard = self._get(dashboard_id)
        widget = dashboard.widgets.filter(pk=widget_id).first()
        if not widget:
            raise DashboardWidget.DoesNotExist(f"Widget {widget_id} not found.")
        serializer = DashboardWidgetWriteSerializer(widget, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        widget = serializer.save()
        self._log('UPDATE', dashboard, operation=f"Widget '{widget.widget_code}' updated",
                  additional_context={'event': 'widget_updated', 'widget_id': str(widget.id)})
        return DashboardWidgetSerializer(widget).data

    @transaction.atomic
    def delete_widget(self, dashboard_id, widget_id):
        dashboard = self._get(dashboard_id)
        widget = dashboard.widgets.filter(pk=widget_id).first()
        if not widget:
            raise DashboardWidget.DoesNotExist(f"Widget {widget_id} not found.")
        code = widget.widget_code
        widget.delete()
        self._log('UPDATE', dashboard, operation=f"Widget '{code}' deleted",
                  additional_context={'event': 'widget_deleted'})
        return {'message': f"Widget '{code}' deleted."}

    def history(self, dashboard_id):
        obj = self._get(dashboard_id)
        return build_object_history(obj, {'id': str(obj.id), 'name': obj.name})
