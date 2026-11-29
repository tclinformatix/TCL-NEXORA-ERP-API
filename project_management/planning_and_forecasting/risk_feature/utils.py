"""
Phase 5 · Part 1 — Risk Management service layer (taxonomy + register + scoring).

Thin ViewSets delegate here. Holds the business logic for the risk matrix config,
risk categories, and the risk register, plus the ``assess`` (re-score) action that
runs the pure ``engine_core.risk_scoring`` functions and persists inherent/residual
score + priority. Responses, escalation, approval and analytics arrive in Parts 2-4.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils.timezone import now

from audit.mixins import AuditLogMixin
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval, NOTIFICATION_APPROVAL_LINK_DICT
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from django.utils.text import capfirst
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project
from sync_consumer.utils import HRMServiceClient
from django.contrib.contenttypes.models import ContentType

from ..models import (
    RiskMatrixConfig, RiskCategory, Risk, RiskResponse, RiskEscalation,
    ProjectSchedule, ScheduleTask, DelayEvent,
    Issue, Assumption, Constraint, PlanningDependency, RootCauseAnalysis, LessonLearned,
    Defect, NonConformanceReport, AuditFinding, Portfolio, Program
)
from ..models.risk import RESPONSE_KIND_CHOICES, RISK_TYPE_CHOICES,RESPONSE_STRATEGY_CHOICES,RISK_STATUS_CHOICES,EFFECTIVENESS_CHOICES,RESPONSE_STATUS_CHOICES,PRIORITY_CHOICES
from ..common import build_object_history, generate_unique_code
from ..engine_core.risk_scoring.scoring import score_risk, residual_score, bucket_priority
from ..engine_core.risk_scoring import analytics as risk_analytics
from ..engine_core.risk_scoring.impact import should_inject, build_delay_event_data
from ..serializers.risk_serializer import (
    RiskMatrixConfigSerializer, RiskCategorySerializer,
    RiskListSerializer, RiskDetailSerializer, RiskWriteSerializer,
    RiskResponseSerializer, RiskResponseWriteSerializer, RiskResponseDetailSerializer,
    RiskEscalationSerializer,
    IssueListSerializer, IssueDetailSerializer, IssueWriteSerializer,
    AssumptionSerializer, ConstraintSerializer, PlanningDependencySerializer,
    RootCauseAnalysisSerializer, LessonLearnedSerializer,
)
from snapshot.serializers import CompanyModelSnapshotListSerializer

import logging
from ..common import scope_project_queryset
from ..common import assert_project_in_scope, user_locations_for
logger = logging.getLogger(__name__)

# Risk statuses that count as "past assessed" (treatment underway) — gated by the
# high/critical-needs-a-response rule.
TREATMENT_STATUSES = {'planned', 'in_treatment', 'mitigated'}


class _BaseRiskUtils:
    """Shared request/company plumbing + audit helpers."""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company, self.user_companies = UserAccessServiceUtils(request).get_user_company()

    @property
    def _user_locations(self):
        """Caller's locations, resolved once per utils instance (None = system context)."""
        if not hasattr(self, '_user_locations_cache'):
            self._user_locations_cache = user_locations_for(self.request)
        return self._user_locations_cache

    def _log(self, action, instance, **kwargs):
        self.audit_logger.log_action(request=self.request, action=action, instance=instance, **kwargs)

    def _changes(self, old, new):
        return self.audit_logger._get_changes(old_data=old, new_data=new)

    # ---- company / scope resolution ----
    def _require_company(self, company_id):
        if not company_id:
            raise ValidationError("Company ID is required")
        SystemManager._check_user_company_permission(self.user_companies, company_id)

    def _project_company(self, project):
        return getattr(getattr(project, 'project_type', None), 'company', None)

    def _resolve_project(self, ref):
        project = (Project.objects.select_related('project_type__company')
                   .filter(Q(pk=ref) | Q(project_code=ref)).first())
        if not project:
            raise ValidationError(f"Project {ref} not found.")
        return assert_project_in_scope(project, self.user_companies, self._user_locations)

    def _resolve_company(self, payload):
        """Resolve + access-check the owning company from a project or an explicit company id."""
        project_ref = payload.get('project')
        if project_ref:
            company = self._project_company(self._resolve_project(project_ref))
            if company:
                return company
        company_id = payload.get('company') or payload.get('company_id')
        if not company_id:
            raise ValidationError("A project or company is required.")
        self._require_company(company_id)
        company = CompanyModelSnapShot.objects.filter(pk=company_id).first()
        if not company:
            raise ValidationError(f"Company {company_id} not found.")
        return company


# ===================== RiskMatrixConfig =====================
class RiskMatrixConfigUtils(_BaseRiskUtils):

    def _get(self, config_id):
        obj = RiskMatrixConfig.objects.filter(pk=config_id, company__in=self.user_companies).first()
        if not obj:
            raise RiskMatrixConfig.DoesNotExist(f"Risk matrix config {config_id} not found.")
        return obj

    def fetch(self):
        qs = RiskMatrixConfig.objects.select_related('company').filter(company__in=self.user_companies)
        company_id = self.request.query_params.get('company_id')
        if company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        qs = qs.order_by('company', 'name')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(RiskMatrixConfigSerializer(page, many=True).data)

    def detail(self, config_id):
        return RiskMatrixConfigSerializer(self._get(config_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        serializer = RiskMatrixConfigSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        if payload.get('is_default'):
            RiskMatrixConfig.objects.filter(company=company, is_default=True).update(is_default=False)
        instance = serializer.save(company=company)
        self._log('CREATE', instance, additional_context={'event': 'risk_matrix_config_created'})
        return RiskMatrixConfigSerializer(instance).data

    @transaction.atomic
    def update(self, config_id, payload):
        obj = self._get(config_id)
        previous = RiskMatrixConfigSerializer(obj).data
        serializer = RiskMatrixConfigSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        if payload.get('is_default'):
            RiskMatrixConfig.objects.filter(company=obj.company, is_default=True).exclude(pk=obj.pk).update(is_default=False)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, RiskMatrixConfigSerializer(instance).data))
        return RiskMatrixConfigSerializer(instance).data

    @transaction.atomic
    def delete(self, config_id):
        obj = self._get(config_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Risk matrix config deleted successfully."

    def history(self, config_id):
        obj = self._get(config_id)
        return build_object_history(obj, {'id': str(obj.id), 'name': obj.name})


# ===================== RiskCategory =====================
class RiskCategoryUtils(_BaseRiskUtils):

    def _get(self, category_id):
        obj = RiskCategory.objects.filter(pk=category_id, company__in=self.user_companies).first()
        if not obj:
            raise RiskCategory.DoesNotExist(f"Risk category {category_id} not found.")
        return obj

    def fetch(self):
        qs = RiskCategory.objects.select_related('company', 'parent').filter(company__in=self.user_companies)
        company_id = self.request.query_params.get('company_id')
        if company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        search = self.request.query_params.get('search')
        if search:
            qs = qs.filter(Q(name__icontains=search.strip()) | Q(code__icontains=search.strip()))
        qs = qs.order_by('company', 'name')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(RiskCategorySerializer(page, many=True).data)

    def detail(self, category_id):
        return RiskCategorySerializer(self._get(category_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        serializer = RiskCategorySerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        code = payload.get('code') or generate_unique_code(RiskCategory, company, 'RCAT')
        instance = serializer.save(company=company, code=code)
        self._log('CREATE', instance, additional_context={'event': 'risk_category_created'})
        return RiskCategorySerializer(instance).data

    @transaction.atomic
    def update(self, category_id, payload):
        obj = self._get(category_id)
        previous = RiskCategorySerializer(obj).data
        serializer = RiskCategorySerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, RiskCategorySerializer(instance).data))
        return RiskCategorySerializer(instance).data

    @transaction.atomic
    def delete(self, category_id):
        obj = self._get(category_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Risk category deleted successfully."

    def history(self, category_id):
        obj = self._get(category_id)
        return build_object_history(obj, {'id': str(obj.id), 'name': obj.name, 'code': obj.code})


# ===================== Risk register =====================
class RiskUtils(_BaseRiskUtils):

    def __init__(self, request):
        super().__init__(request)
        self.erp_signatory_approval_utils = ERPSignatoryApprovalUtils(request)

    def _get(self, risk_id):
        obj = (Risk.objects.select_related('company', 'category', 'owner', 'project')
               .filter(pk=risk_id, company__in=self.user_companies).first())
        if not obj:
            raise Risk.DoesNotExist(f"Risk {risk_id} not found.")
        return obj

    def _active_config(self, company):
        return (RiskMatrixConfig.objects.filter(company=company, is_default=True).first()
                or RiskMatrixConfig.objects.filter(company=company).order_by('name').first())

    def _apply_scores(self, risk, config):
        """Recompute inherent/residual score + priority onto the risk (no save)."""
        risk.inherent_score = score_risk(risk.probability_level, risk.impact_level, config)
        risk.residual_score = residual_score(
            risk.residual_probability_level, risk.residual_impact_level, config,
            fallback_probability_level=risk.probability_level,
            fallback_impact_level=risk.impact_level,
        )
        # Priority follows the worst of inherent vs residual exposure.
        worst = risk.inherent_score if risk.inherent_score >= risk.residual_score else risk.residual_score
        risk.priority = bucket_priority(worst, config)
        return risk
    
    def utils(self):
        """
        MetadataBuilder contract: ``?static=true`` -> choices and ``companies``;
        ``portfolio`` / ``risk_categories`` / ``employee`` -> the company of
        ``?project=<code>``, and ``project_schedules`` -> that project's, paged;
        ``program`` needs ``portfolio_id`` and ``schedule_task`` ``project_schedule_id``.
        """
        builder = MetadataBuilder(self.request)
        levels = {str(level): str(level) for level in range(1, 6)}
        if builder.wants('static'):
            builder.add_choices('threat_type', RISK_TYPE_CHOICES)
            builder.add_choices('response_strategy', RESPONSE_STRATEGY_CHOICES)
            builder.add_choices('risk_status', RISK_STATUS_CHOICES)
            builder.add_value('probability_levels', levels)
            builder.add_value('impact_levels', levels)
            builder.add_companies(self.user_companies)
        if builder.wants('portfolio'):
            builder.add_list('portfolio', Portfolio.objects.filter(company__id=builder.require_project_company('project')).order_by('name'),
                             ['id', 'code', 'name'], ['code', 'name'])
        if builder.wants('risk_categories'):
            builder.add_list('risk_categories', RiskCategory.objects.filter(company__id=builder.require_project_company('project')).order_by('name'),
                             ['id', 'code', 'name'], ['code', 'name'])
        if builder.wants('employee'):
            builder.require_project_company('project')
            builder.add_employees('employee', location_scoped=False, active_only=False)
        if builder.wants('project_schedules'):
            builder.required_param('project', 'Project')
            builder.require_project_company('project')
            builder.add_list('project_schedules',
                             ProjectSchedule.objects.filter(project__project_code=builder.project_code).order_by('title'),
                             ['id', 'title'], ['title'])
        if builder.wants('program'):
            builder.add_list('program',
                             Program.objects.filter(portfolio__id=builder.required_param('portfolio_id', 'Portfolio'))
                             .order_by('name'),
                             ['id', 'code', 'name'], ['code', 'name'])
        if builder.wants('schedule_task'):
            builder.add_list('schedule_task',
                             ScheduleTask.objects.filter(
                                 schedule__id=builder.required_param('project_schedule_id', 'Project schedule'))
                             .order_by('wbs_code', 'task_name'),
                             ['id', 'task_name'], ['task_name', 'wbs_code'])
        return builder.build()

    def fetch(self):
        qs = (Risk.objects.select_related('company', 'category', 'owner', 'project')
              .filter(company__in=self.user_companies))
        company_id = self.request.query_params.get('company_id')
        if company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        params = self.request.query_params
        project = params.get('project')
        if project:
            qs = scope_project_queryset(qs, project, self._user_locations)
        for field in ('level', 'status', 'priority', 'risk_type', 'category'):
            value = params.get(field)
            if value and value != 'All':
                qs = qs.filter(**{field: value})
        owner = params.get('owner')
        if owner:
            qs = qs.filter(owner__id=owner)
        search = params.get('search')
        if search:
            qs = qs.filter(Q(title__icontains=search.strip()) | Q(risk_ref__icontains=search.strip())
                           | Q(description__icontains=search.strip()))
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(RiskListSerializer(page, many=True).data)

    def detail(self, risk_id):
        return RiskDetailSerializer(self._get(risk_id),context={'request': self.request}).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        serializer = RiskWriteSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        risk_ref = payload.get('risk_ref') or generate_unique_code(Risk, company, 'RISK', field='risk_ref')
        instance = serializer.save(company=company, risk_ref=risk_ref)
        self._apply_scores(instance, self._active_config(company))
        instance.save(update_fields=['inherent_score', 'residual_score', 'priority', 'updated_at'])
        self._log('CREATE', instance, operation=f"Risk identified ({instance.risk_ref})",
                  additional_context={'event': 'risk_created', 'priority': instance.priority})
        return RiskDetailSerializer(instance,context={'request': self.request}).data

    @transaction.atomic
    def update(self, risk_id, payload):
        obj = self._get(risk_id)
        previous = RiskDetailSerializer(obj,context={'request': self.request}).data
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        # Business rule: high/critical risks need ≥1 response before entering treatment.
        new_status = data.get('status')
        if new_status in TREATMENT_STATUSES and obj.priority in ('high', 'critical'):
            if not obj.responses.exists():
                raise ValidationError(
                    f"A {obj.priority} risk requires at least one response before moving to '{new_status}'.")
        serializer = RiskWriteSerializer(obj, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        # Re-score whenever a scoring input changes.
        if any(k in data for k in ('probability_level', 'impact_level',
                                   'residual_probability_level', 'residual_impact_level')):
            self._apply_scores(instance, self._active_config(instance.company))
            instance.save(update_fields=['inherent_score', 'residual_score', 'priority', 'updated_at'])
        self._log('UPDATE', instance, changes=self._changes(previous, RiskDetailSerializer(instance,context={'request': self.request}).data))
        # Keep the Phase-4 DelayEvent in step when status / schedule impact changes (advisory).
        if 'status' in data or 'schedule_impact_days' in data:
            try:
                self._sync_schedule_impact(instance)
            except Exception as e:
                logger.warning(f"Risk schedule-impact sync skipped for {instance.pk}: {e}")
        # A risk that has occurred spawns a linked Issue (once).
        if data.get('status') == 'occurred':
            self._spawn_issue(instance)
        return RiskDetailSerializer(instance,context={'request': self.request}).data

    def _spawn_issue(self, risk):
        """Auto-create a linked Issue when a risk occurs (idempotent on source_risk)."""
        if Issue.objects.filter(source_risk=risk).exists():
            return None
        issue_ref = generate_unique_code(Issue, risk.company, 'ISSUE', field='issue_ref')
        severity = risk.priority if risk.priority in ('low', 'medium', 'high', 'critical') else 'medium'
        issue = Issue.objects.create(
            company=risk.company, issue_ref=issue_ref, level=risk.level,
            portfolio=risk.portfolio_id and risk.portfolio, program=risk.program_id and risk.program,
            project=risk.project_id and risk.project, task=risk.task_id and risk.task,
            source_risk=risk, title=f"[From {risk.risk_ref}] {risk.title}",
            description=risk.description, severity=severity, priority=risk.priority,
            status='open', owner=risk.owner_id and risk.owner,
        )
        self._log('CREATE', issue, operation=f"Issue spawned from risk {risk.risk_ref}",
                  additional_context={'event': 'risk_occurred', 'risk': str(risk.pk), 'issue_id': str(issue.id)})
        return issue

    @transaction.atomic
    def close(self, risk_id, payload):
        """Close a risk with a documented reason; flags whether to capture a lesson."""
        risk = self._get(risk_id)
        reason = (payload.get('closure_reason') or payload.get('reason') or '').strip()
        if not reason:
            raise ValidationError("A closure reason is required to close a risk.")
        risk.status = 'closed'
        risk.closure_reason = reason
        risk.closed_at = now()
        risk.save(update_fields=['status', 'closure_reason', 'closed_at', 'updated_at'])
        # Closing removes any live schedule delay.
        DelayEvent.objects.filter(delay_type='risk', source_reference=risk.risk_ref) \
            .exclude(status='resolved').update(status='resolved')
        self._log('UPDATE', risk, operation="Risk closed",
                  additional_context={'event': 'risk_closed', 'reason': reason})
        return {'risk_id': str(risk.pk), 'status': risk.status,
                'prompt_lesson': risk.priority in ('high', 'critical')}

    @transaction.atomic
    def delete(self, risk_id):
        obj = self._get(risk_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Risk deleted successfully."

    @transaction.atomic
    def assess(self, risk_id):
        """(Re)score a risk from the active matrix config and bucket its priority."""
        risk = self._get(risk_id)
        config = self._active_config(risk.company)
        self._apply_scores(risk, config)
        if risk.status == 'identified':
            risk.status = 'assessed'
        risk.save(update_fields=['inherent_score', 'residual_score', 'priority', 'status', 'updated_at'])
        self._log('UPDATE', risk, operation="Risk re-scored",
                  additional_context={'event': 'risk_assessed',
                                      'inherent': str(risk.inherent_score),
                                      'residual': str(risk.residual_score),
                                      'priority': risk.priority})
        return RiskDetailSerializer(risk,context={'request': self.request}).data

    # ---- acceptance approval (signatory engine) ----
    @transaction.atomic
    def submit_acceptance(self, risk_id):
        """Route an 'accept' decision through the generic Signatory Engine."""
        risk = self._get(risk_id)
        if risk.response_strategy != 'accept':
            raise ValidationError("Only risks with response_strategy='accept' can be submitted for acceptance.")
        if not (risk.acceptance_justification or '').strip():
            raise ValidationError("A documented acceptance justification is required before submitting.")
        if risk.status in ('accepted', 'closed'):
            raise ValidationError(f"Risk is already {risk.status}.")
        
        company = risk.company 
        content_type = SystemManager._get_content_type("Risk")
        try:
            engine = ERPSignatoryEngine.objects.get(company=company, task_content_type=content_type)
        except ERPSignatoryEngine.DoesNotExist:
            raise ValidationError("No signatory engine is configured for Risk for this company.")

        has_previous_approvals = ERPSignatoryApproval.all_objects.filter(
            task_content_type=content_type, task_object_id=str(risk.pk),
        ).exists()
        if has_previous_approvals:
            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            title = f'Risk Approval Required: {risk.title}'
            description = f'Risk "{risk.title}" requires approval.'
            ERPSignatoryApproval.reset_all_approvals(risk)
            ERPSignatoryApproval.notify_current_layer(risk, title, description, model_name)
        else:
            self.erp_signatory_approval_utils.create_approvals_for_task({
                'signatory_engine_id': engine.pk,
                'task_object_id': risk.pk,
                'model_name': 'Risk',
            })
        self._log('UPDATE', risk, operation="Risk acceptance submitted for approval",
                  additional_context={'event': 'risk_acceptance_submitted'})
        return {
            'risk_id': str(risk.pk), 'status': risk.status,
            'approval_status': ERPSignatoryApproval.get_task_status(risk),
        }
    
    @staticmethod
    def _notify_requester(instance, notified_by, model_name, title, description):
        """Best-effort HRM notification to the employee who should hear about a decision."""
        if not notified_by:
            return
        path_template = NOTIFICATION_APPROVAL_LINK_DICT.get(model_name)
        if not path_template:
            return
        company_snapshot = CompanyModelSnapShot.objects.filter(
            reference_id=notified_by.company_reference_id
        ).first()
        if not company_snapshot:
            return
        if model_name == 'Risk':
            link = path_template.format(project_code=instance.project.project_code, id=instance.pk)
        else:
            link = path_template.format(project_code=instance.risk.project.project_code, risk_id=instance.risk.pk,id=instance.pk)
        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': notified_by.employee_id,
            'company_id': notified_by.company_reference_id,
            'link': link,
            'title': title,
            'description': description,
        })

    @staticmethod
    def get_main_status(task_object_id):
        risk = Risk.objects.get(pk=task_object_id)
        return risk.status.lower()

    @transaction.atomic
    def escalate(self, risk_id, payload):
        """Record an escalation trail row and notify the target (best-effort)."""
        risk = self._get(risk_id)
        escalated_to = payload.get('escalated_to')
        if not escalated_to:
            raise ValidationError("escalated_to (employee) is required.")
        data = dict(payload)
        data['risk'] = risk.pk
        data['level_after'] = payload.get('level_after') or risk.priority
        serializer = RiskEscalationSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(risk=risk, level_before=risk.priority)
        self._log('UPDATE', risk, operation="Risk escalated",
                  additional_context={'event': 'escalation', 'to': str(escalated_to),
                                      'level_before': risk.priority, 'escalation_id': str(instance.id)})
        self._notify_escalation(risk, instance)
        return RiskEscalationSerializer(instance).data

    def _notify_escalation(self, risk, escalation):
        """Send an HRM notification to the escalation target; never breaks the txn."""
        try:
            from sync_consumer.utils import HRMServiceClient
            target = escalation.escalated_to
            if not target:
                return
            HRMServiceClient().post('sync_provider/send-notification/', {
                'employee_id': target.employee_id,
                'company_id': target.company_reference_id,
                'link': f"planning-forecasting/projects/{risk.project.project_code}/risks/{risk.id}",
                'title': f"Risk escalated: {risk.risk_ref}",
                'description': escalation.reason or f"Risk {risk.risk_ref} ({risk.priority}) has been escalated to you.",
            })
        except Exception as e:
            logger.warning(f"Risk escalation notification not sent for {risk.pk}: {e}")

    def fetch_escalations(self, risk_id):
        risk = self._get(risk_id)
        return RiskEscalationSerializer(risk.escalations.all(), many=True).data

    # ---- signatory post-resolution hooks (system-triggered) ----
    @staticmethod
    @transaction.atomic
    def post_risk_acceptance_approval(risk_id):
        risk = Risk.objects.filter(pk=risk_id).first()
        if not risk:
            return
        risk.status = 'accepted'
        risk.save(update_fields=['status', 'updated_at'])
        RiskUtils._notify_requester(
            risk, risk.created_by, 'Risk',
            title=f'Risk Accepted: {risk.risk_ref}',
            description=f'Risk "{risk.risk_ref}" has been accepted.',
        )

    @staticmethod
    @transaction.atomic
    def post_risk_acceptance_rejection(risk_id):
        """Acceptance rejected → return the risk to treatment for an alternative strategy."""
        risk = Risk.objects.filter(pk=risk_id).first()
        if not risk:
            return
        risk.status = 'in_treatment' if risk.responses.exists() else 'assessed'
        risk.save(update_fields=['status', 'updated_at'])
        RiskUtils._notify_requester(
            risk, risk.created_by, 'Risk',
            title=f'Risk Rejected: {risk.risk_ref}',
            description=f'Risk "{risk.risk_ref}" has been rejected.',
        )

    # ---- schedule impact injection (Phase 4 DelayEvent) ----
    def _resolve_schedule(self, risk):
        """The schedule the risk impacts: the task's schedule, else the project's schedule."""
        if risk.task_id:
            task = ScheduleTask.objects.select_related('schedule').filter(pk=risk.task_id).first()
            if task:
                return task.schedule, task
        if risk.project_id:
            schedule = (ProjectSchedule.objects.filter(project=risk.project_id)
                        .order_by('-created_at').first())
            return schedule, None
        return None, None

    def sync_schedule_impact(self, risk_id):
        """
        Inject/update a Phase-4 ``DelayEvent(delay_type='risk')`` for an in-treatment/
        occurred risk that carries ``schedule_impact_days``. Idempotent on
        (schedule, source_reference=risk_ref). Returns the DelayEvent id or a note.
        """
        risk = self._get(risk_id)
        return self._sync_schedule_impact(risk, raise_if_no_schedule=True)

    @transaction.atomic
    def _sync_schedule_impact(self, risk, raise_if_no_schedule=False):
        if not should_inject(risk.status, risk.schedule_impact_days):
            # If a delay was previously injected but the risk no longer warrants one, resolve it.
            DelayEvent.objects.filter(delay_type='risk', source_reference=risk.risk_ref) \
                .exclude(status='resolved').update(status='resolved')
            return {'message': 'No active schedule impact for this risk; any prior delay resolved.'}

        schedule, task = self._resolve_schedule(risk)
        if not schedule:
            if raise_if_no_schedule:
                raise ValidationError("No project schedule found to inject the risk delay into.")
            return {'message': 'No schedule resolved; delay not injected.'}

        impact_on_critical = bool(task and task.is_critical_path)
        data = build_delay_event_data(
            risk_status=risk.status, schedule_impact_days=risk.schedule_impact_days,
            start_date=risk.identified_date or now().date(), risk_ref=risk.risk_ref,
            description=f"Risk {risk.risk_ref}: {risk.title}", impact_on_critical=impact_on_critical,
        )
        delay, created = DelayEvent.objects.update_or_create(
            schedule=schedule, delay_type='risk', source_reference=risk.risk_ref,
            defaults={**data, 'task': task},
        )
        self._log('CREATE' if created else 'UPDATE', delay,
                  operation=f"Risk schedule impact {'injected' if created else 'updated'} ({risk.risk_ref})",
                  additional_context={'event': 'risk_schedule_impact', 'risk': str(risk.pk),
                                      'expected_days': risk.schedule_impact_days})
        return {'delay_event_id': str(delay.id), 'created': created, 'status': delay.status,
                'expected_days': delay.expected_days}

    def history(self, risk_id):
        obj = self._get(risk_id)
        return build_object_history(obj, {'id': str(obj.id), 'risk_ref': obj.risk_ref,
                                          'title': obj.title, 'status': obj.status})


# ===================== RiskResponse =====================
class RiskResponseUtils(_BaseRiskUtils):

    def __init__(self, request):
        super().__init__(request)
        self.erp_signatory_approval_utils = ERPSignatoryApprovalUtils(request)

    def utils(self):
        """MetadataBuilder contract: ``?static=true`` / ``?employee=true`` (company of ``?project_code=<code>``)."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('response_kinds', RESPONSE_KIND_CHOICES)
            builder.add_choices('effectiveness', EFFECTIVENESS_CHOICES)
            builder.add_choices('status', RESPONSE_STATUS_CHOICES)
            builder.add_companies(self.user_companies)
        if builder.wants('employee'):
            builder.require_project_company('project_code')
            builder.add_employees('employee', location_scoped=False, active_only=False)
        return builder.build()

    def _get(self, response_id):
        obj = (RiskResponse.objects.select_related('risk__company', 'owner')
               .filter(pk=response_id, risk__company__in=self.user_companies).first())
        if not obj:
            raise RiskResponse.DoesNotExist(f"Risk response {response_id} not found.")
        return obj

    def _get_risk(self, risk_id):
        risk = Risk.objects.filter(pk=risk_id, company__in=self.user_companies).first()
        if not risk:
            raise ValidationError("Risk not found or not accessible.")
        return risk

    def fetch(self, risk_id):
        risk = self._get_risk(risk_id)
        qs = risk.responses.select_related('owner').all().order_by('due_date')
        return RiskResponseSerializer(qs, many=True,context={'request': self.request}).data

    def detail(self, response_id):
        return RiskResponseDetailSerializer(self._get(response_id),context={'request': self.request}).data

    @transaction.atomic
    def create(self, payload):
        risk = self._get_risk(payload.get('risk'))
        serializer = RiskResponseWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(risk=risk)
        self._log('CREATE', instance, operation=f"Risk response added ({instance.response_kind})",
                  additional_context={'event': 'risk_response_created', 'risk': str(risk.pk)})
        return RiskResponseSerializer(instance,context={'request': self.request}).data

    @transaction.atomic
    def update(self, response_id, payload):
        obj = self._get(response_id)
        previous = RiskResponseSerializer(obj,context={'request': self.request}).data
        serializer = RiskResponseWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, RiskResponseSerializer(instance,context={'request': self.request}).data))
        return RiskResponseSerializer(instance,context={'request': self.request}).data

    @transaction.atomic
    def delete(self, response_id):
        obj = self._get(response_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Risk response deleted successfully."

    @transaction.atomic
    def submit(self, response_id):
        """Route a response for sign-off through the generic Signatory Engine."""
        response = self._get(response_id)
        if response.approval_status in ('submitted', 'approved'):
            raise ValidationError(f"Response is already {response.approval_status}.")

        company = response.risk.company
        content_type = SystemManager._get_content_type("RiskResponse")
        try:
            engine = ERPSignatoryEngine.objects.get(company=company, task_content_type=content_type)
        except ERPSignatoryEngine.DoesNotExist:
            raise ValidationError("No signatory engine is configured for Risk Response sign-off for this company.")

        response.approval_status = 'submitted'
        response.save(update_fields=['approval_status', 'updated_at'])

        has_previous_approvals = ERPSignatoryApproval.all_objects.filter(
            task_content_type=content_type, task_object_id=str(response.pk),
        ).exists()
        if has_previous_approvals:
            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            title = f'Risk Response Approval Required for the Risk: {response.risk.title}'
            description = f'Risk Response for the Risk: "{response.risk.title}" requires approval.'
            ERPSignatoryApproval.reset_all_approvals(response)
            ERPSignatoryApproval.notify_current_layer(response, title, description, model_name)
        else:
            self.erp_signatory_approval_utils.create_approvals_for_task({
                'signatory_engine_id': engine.pk,
                'task_object_id': response.pk,
                'model_name': 'RiskResponse',
            })
        self._log('UPDATE', response, operation="Risk response submitted for sign-off",
                  additional_context={'event': 'risk_response_submitted'})
        return {
            'response_id': str(response.pk), 'approval_status': response.approval_status,
            'signatory_status': ERPSignatoryApproval.get_task_status(response),
        }

    def history(self, response_id):
        obj = self._get(response_id)
        return build_object_history(obj, {'id': str(obj.id), 'response_kind': obj.response_kind,
                                          'status': obj.status, 'approval_status': obj.approval_status})

    # ---- signatory post-resolution hooks (system-triggered) ----

    @staticmethod
    def get_main_status(task_object_id):
        risk_responses = RiskResponse.objects.get(pk=task_object_id)
        return risk_responses.approval_status.lower()
    
    @staticmethod
    @transaction.atomic
    def post_response_approval(response_id):
        response = RiskResponse.objects.filter(pk=response_id).first()
        if not response:
            return
        response.approval_status = 'approved'
        response.approved_at = now()
        response.save(update_fields=['approval_status', 'approved_at', 'updated_at'])
        RiskUtils._notify_requester(
            response, response.created_by, 'RiskResponse',
            title=f'Risk Response Approved for the Risk: {response.risk.title}',
            description=f'Risk Response for the Risk: "{response.risk.title}" has been approved.',
        )

    @staticmethod
    @transaction.atomic
    def post_response_rejection(response_id):
        response = RiskResponse.objects.filter(pk=response_id).first()
        if not response:
            return
        response.approval_status = 'rejected'
        response.save(update_fields=['approval_status', 'updated_at'])
        RiskUtils._notify_requester(
            response, response.created_by, 'RiskResponse',
            title=f'Risk Response Rejected for the Risk: {response.risk.title}',
            description=f'Risk Response for the Risk: "{response.risk.title}" has been rejected.',
        )


# ===================== Risk analytics (matrix / heatmap / exposure) =====================
class RiskAnalyticsUtils(_BaseRiskUtils):
    """Read-only matrix/heatmap/exposure aggregations over a scoped set of risks."""

    OPEN_STATUSES = ('identified', 'assessed', 'planned', 'in_treatment', 'occurred')

    def _active_config(self, company):
        return (RiskMatrixConfig.objects.filter(company=company, is_default=True).first()
                or RiskMatrixConfig.objects.filter(company=company).order_by('name').first())

    def _scoped_risks(self):
        """
        Filter the register by company AND by the project asked for, widening to
        a portfolio/program/task only when an explicit scope/ref says to.

        `project` used to resolve the company and nothing else: narrowing needed
        a separate `scope=project&ref=<code>`, which nothing sent. So the project
        workspace's exposure card and "top critical threats" listed every risk in
        the company, beside a heatmap (drawn from the properly scoped register
        call) showing one -- the panel said "5 risks plotted" over a single cell.

        The lookup goes through `_resolve_project` for the same reason: the bare
        `Project.objects.get` was scoped to neither company nor location, and
        raised DoesNotExist -- a 500 -- for a code that simply is not there.
        """
        params = self.request.query_params
        project_ref = params.get('project')
        if not project_ref:
            raise ValidationError("Project Code is required.")

        project = self._resolve_project(project_ref)
        company = self._project_company(project)
        qs = Risk.objects.filter(company=company)
        scope = params.get('scope')
        ref = params.get('ref')
        if scope and ref:
            if scope == 'project':
                qs = qs.filter(Q(project__pk=ref) | Q(project__project_code=ref))
            elif scope in ('portfolio', 'program', 'task'):
                qs = qs.filter(**{f"{scope}__pk": ref})
            else:
                raise ValidationError("scope must be one of portfolio/program/project/task.")
        else:
            qs = qs.filter(project=project)
        if params.get('include') != 'all':
            qs = qs.filter(status__in=self.OPEN_STATUSES)
        return company, list(qs)

    def matrix(self):
        company, risks = self._scoped_risks()
        return risk_analytics.build_matrix(risks, self._active_config(company))

    def heatmap(self):
        company, risks = self._scoped_risks()
        return risk_analytics.build_heatmap(risks, self._active_config(company))

    def exposure(self):
        company, risks = self._scoped_risks()
        try:
            top_n = int(self.request.query_params.get('top_n', 10))
        except (TypeError, ValueError):
            top_n = 10
        result = risk_analytics.total_exposure(risks)
        result['top_risks'] = risk_analytics.top_risks(risks, top_n)
        result['trend'] = risk_analytics.risk_trend(risks)
        return result


# ===================== Issue register =====================
class IssueUtils(_BaseRiskUtils):

    RESOLVED_STATUSES = {'resolved', 'closed'}

    def utils(self):
        """MetadataBuilder contract: ``?static=true`` / ``?employee=true`` (company of ``?project=<code>``)."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('issue_levels', Issue.SEVERITY_CHOICES)
            # `priority` is a stored, indexed, displayed field, but its choices
            # were never offered here -- so the modal had nothing to build a
            # picker from and every issue stayed on the model default while the
            # register printed a Priority column as though it meant something.
            builder.add_choices('priority', PRIORITY_CHOICES)
            builder.add_choices('status', Issue.STATUS_CHOICES)
            builder.add_companies(self.user_companies)
        if builder.wants('employee'):
            project_code = builder.param('project')
            if project_code:
                # Scoped resolve, like every other per-project read here.
                builder.company_id = str(self._project_company(self._resolve_project(project_code)).pk)
            builder.add_employees('employee', location_scoped=False, active_only=False)
        return builder.build()

    def _get(self, issue_id):
        obj = (Issue.objects.select_related('company', 'owner', 'project', 'source_risk')
               .filter(pk=issue_id, company__in=self.user_companies).first())
        if not obj:
            raise Issue.DoesNotExist(f"Issue {issue_id} not found.")
        return obj

    def _has_rca(self, issue):
        ct = ContentType.objects.get_for_model(Issue)
        return RootCauseAnalysis.objects.filter(content_type=ct, object_id=str(issue.pk)).exists()

    def fetch(self):
        qs = (Issue.objects.select_related('company', 'owner', 'project', 'source_risk')
              .filter(company__in=self.user_companies))
        params = self.request.query_params
        company_id = params.get('company_id')
        if company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        project = params.get('project')
        if project:
            qs = scope_project_queryset(qs, project, self._user_locations)
        for field in ('level', 'status', 'severity', 'priority'):
            value = params.get(field)
            if value and value != 'All':
                qs = qs.filter(**{field: value})
        search = params.get('search')
        if search:
            qs = qs.filter(Q(title__icontains=search.strip()) | Q(issue_ref__icontains=search.strip()))
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(IssueListSerializer(page, many=True).data)

    def detail(self, issue_id):
        return IssueDetailSerializer(self._get(issue_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        serializer = IssueWriteSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        issue_ref = payload.get('issue_ref') or generate_unique_code(Issue, company, 'ISSUE', field='issue_ref')
        instance = serializer.save(company=company, issue_ref=issue_ref)
        self._log('CREATE', instance, operation=f"Issue raised ({instance.issue_ref})",
                  additional_context={'event': 'issue_created'})
        return IssueDetailSerializer(instance).data

    @transaction.atomic
    def update(self, issue_id, payload):
        obj = self._get(issue_id)
        new_status = payload.get('status')
        if new_status in self.RESOLVED_STATUSES and obj.severity in ('high', 'critical'):
            if not self._has_rca(obj):
                raise ValidationError(
                    f"A {obj.severity} issue requires a root-cause analysis before it can be {new_status}.")
        previous = IssueDetailSerializer(obj).data
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        serializer = IssueWriteSerializer(obj, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, IssueDetailSerializer(instance).data))
        return IssueDetailSerializer(instance).data

    @transaction.atomic
    def delete(self, issue_id):
        obj = self._get(issue_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Issue deleted successfully."

    def history(self, issue_id):
        obj = self._get(issue_id)
        return build_object_history(obj, {'id': str(obj.id), 'issue_ref': obj.issue_ref,
                                          'title': obj.title, 'status': obj.status})


# ===================== Scoped logs (assumptions / constraints / dependencies) =====================
class _ScopedLogUtils(_BaseRiskUtils):
    """Shared CRUD for the simple scope-linked governance logs."""

    model = None
    serializer = None
    search_fields = ()
    filter_fields = ()
    noun = "record"

    def _get(self, obj_id):
        obj = self.model.objects.filter(pk=obj_id, company__in=self.user_companies).first()
        if not obj:
            raise self.model.DoesNotExist(f"{self.noun} {obj_id} not found.")
        return obj

    def utils(self):
        """MetadataBuilder contract: ``?static=true`` -> each filter field's choices and ``companies``."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            for field_name in self.filter_fields:
                field = self.model._meta.get_field(field_name)
                builder.add_value(field_name, dict(field.choices) if field.choices else {})
            builder.add_companies(self.user_companies)
        return builder.build()

    def fetch(self):
        qs = self.model.objects.filter(company__in=self.user_companies)
        params = self.request.query_params
        project = params.get('project')
        if not project:
            raise ValidationError("Project is required")
        qs = scope_project_queryset(qs, project, self._user_locations)
        for field in self.filter_fields:
            value = params.get(field)
            if value and value != 'All':
                qs = qs.filter(**{field: value})
        search = params.get('search')
        if search and self.search_fields:
            q = Q()
            for f in self.search_fields:
                q |= Q(**{f"{f}__icontains": search.strip()})
            qs = qs.filter(q)
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(self.serializer(page, many=True).data)

    def detail(self, obj_id):
        return self.serializer(self._get(obj_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        serializer = self.serializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(company=company)
        self._log('CREATE', instance, additional_context={'event': f'{self.model.__name__.lower()}_created'})
        return self.serializer(instance).data

    @transaction.atomic
    def update(self, obj_id, payload):
        obj = self._get(obj_id)
        previous = self.serializer(obj).data
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        serializer = self.serializer(obj, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, self.serializer(instance).data))
        return self.serializer(instance).data

    @transaction.atomic
    def delete(self, obj_id):
        obj = self._get(obj_id)
        self._log('DELETE', obj)
        obj.delete()
        return f"{self.noun} deleted successfully."

    def history(self, obj_id):
        obj = self._get(obj_id)
        return build_object_history(obj, {'id': str(obj.id)})


class AssumptionUtils(_ScopedLogUtils):
    model = Assumption
    serializer = AssumptionSerializer
    search_fields = ('statement',)
    filter_fields = ('validity', 'status', 'level')
    noun = "Assumption"


class ConstraintUtils(_ScopedLogUtils):
    model = Constraint
    serializer = ConstraintSerializer
    search_fields = ('description',)
    filter_fields = ('constraint_type', 'severity', 'status', 'level')
    noun = "Constraint"


class PlanningDependencyUtils(_ScopedLogUtils):
    model = PlanningDependency
    serializer = PlanningDependencySerializer
    search_fields = ('description', 'depends_on_ref')
    filter_fields = ('dependency_type', 'status', 'level')
    noun = "Planning dependency"


# ===================== Root Cause Analysis (generic) =====================
class RootCauseAnalysisUtils(_BaseRiskUtils):

    TARGET_MODELS = {'risk': Risk, 'issue': Issue, 'defect': Defect,
                     'ncr': NonConformanceReport, 'auditfinding': AuditFinding}

    def _resolve_target(self, target_type, target_id):
        model = self.TARGET_MODELS.get(target_type)
        if not model:
            raise ValidationError(f"target_type must be one of {', '.join(self.TARGET_MODELS)}.")
        target = model.objects.filter(pk=target_id, company__in=self.user_companies).first()
        if not target:
            raise ValidationError(f"{target_type} {target_id} not found or not accessible.")
        return target

    def _get(self, rca_id):
        obj = RootCauseAnalysis.objects.filter(pk=rca_id, company__in=self.user_companies).first()
        if not obj:
            raise RootCauseAnalysis.DoesNotExist(f"RCA {rca_id} not found.")
        return obj

    def fetch(self):
        params = self.request.query_params
        target_type = params.get('target_type')
        target_id = params.get('target_id')
        if not (target_type and target_id):
            raise ValidationError("target_type and target_id are required.")
        target = self._resolve_target(target_type, target_id)
        ct = ContentType.objects.get_for_model(self.TARGET_MODELS[target_type])
        qs = RootCauseAnalysis.objects.filter(content_type=ct, object_id=str(target.pk)).order_by('-created_at')
        return RootCauseAnalysisSerializer(qs, many=True).data

    def detail(self, rca_id):
        return RootCauseAnalysisSerializer(self._get(rca_id)).data

    @transaction.atomic
    def create(self, payload):
        target = self._resolve_target(payload.get('target_type'), payload.get('target_id'))
        ct = ContentType.objects.get_for_model(self.TARGET_MODELS[payload.get('target_type')])
        serializer = RootCauseAnalysisSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(company=target.company, content_type=ct, object_id=str(target.pk))
        self._log('CREATE', instance, operation=f"RCA ({instance.method}) added",
                  additional_context={'event': 'rca_created', 'target_type': payload.get('target_type'),
                                      'target_id': str(target.pk)})
        return RootCauseAnalysisSerializer(instance).data

    @transaction.atomic
    def update(self, rca_id, payload):
        obj = self._get(rca_id)
        previous = RootCauseAnalysisSerializer(obj).data
        serializer = RootCauseAnalysisSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, RootCauseAnalysisSerializer(instance).data))
        return RootCauseAnalysisSerializer(instance).data

    @transaction.atomic
    def delete(self, rca_id):
        obj = self._get(rca_id)
        self._log('DELETE', obj)
        obj.delete()
        return "RCA deleted successfully."


# ===================== Lessons Learned =====================
class LessonLearnedUtils(_BaseRiskUtils):

    def _get(self, lesson_id):
        obj = LessonLearned.objects.filter(pk=lesson_id, company__in=self.user_companies).first()
        if not obj:
            raise LessonLearned.DoesNotExist(f"Lesson {lesson_id} not found.")
        return obj
    
    def utils(self):
        """MetadataBuilder contract: ``?static=true`` / ``?risk_categories=true`` (company of ``?project=<code>``)."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('source_type', LessonLearned.SOURCE_TYPE_CHOICES)
            builder.add_choices('visibility', LessonLearned.VISIBILITY_CHOICES)
            builder.add_companies(self.user_companies)
        if builder.wants('risk_categories'):
            builder.add_list('risk_categories', RiskCategory.objects.filter(company__id=builder.require_project_company('project')).order_by('name'),
                             ['id', 'code', 'name'], ['code', 'name'])
        return builder.build()

    def fetch(self):
        qs = LessonLearned.objects.select_related('category', 'project').filter(company__in=self.user_companies)
        params = self.request.query_params
        for field in ('source_type', 'visibility', 'category'):
            value = params.get(field)
            if value and value != 'All':
                qs = qs.filter(**{field: value})
        project = params.get('project')
        if not project:
            raise ValidationError("Project is required")
        qs = scope_project_queryset(qs, project, self._user_locations)
        q = params.get('q') or params.get('search')
        if q:
            term = q.strip()
            qs = qs.filter(
                Q(title__icontains=term) | Q(what_happened__icontains=term)
                | Q(what_to_improve__icontains=term) | Q(recommendation__icontains=term)
                | Q(tags__icontains=term))
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(LessonLearnedSerializer(page, many=True).data)

    def detail(self, lesson_id):
        return LessonLearnedSerializer(self._get(lesson_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        serializer = LessonLearnedSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(company=company)
        self._log('CREATE', instance, operation="Lesson captured",
                  additional_context={'event': 'lesson_created'})
        return LessonLearnedSerializer(instance).data

    @transaction.atomic
    def update(self, lesson_id, payload):
        obj = self._get(lesson_id)
        previous = LessonLearnedSerializer(obj).data
        serializer = LessonLearnedSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, LessonLearnedSerializer(instance).data))
        return LessonLearnedSerializer(instance).data

    @transaction.atomic
    def delete(self, lesson_id):
        obj = self._get(lesson_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Lesson deleted successfully."

    def history(self, lesson_id):
        obj = self._get(lesson_id)
        return build_object_history(obj, {'id': str(obj.id), 'title': obj.title})