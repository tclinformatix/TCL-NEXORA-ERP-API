"""
Phase 7 · Part 1 — Quality Planning service layer (standards + plans + acceptance criteria).

Thin ViewSets delegate here. Holds the business logic for the quality standards
master, project/program quality plans (with their governing standards M2M), and
the generic acceptance-criteria register that gates Phase-1 deliverable/milestone
acceptance via ``engine_core.quality.acceptance``.

Inspection/test plans, checklists, defects, NCR/CAPA, audit findings and KPIs
arrive in later parts (Parts 2-6).
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum, Count
from django.utils.timezone import now, localdate
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst
from audit.mixins import AuditLogMixin
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval,NOTIFICATION_APPROVAL_LINK_DICT
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from sync_consumer.utils import HRMServiceClient
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project
from project_management.planning_and_forecasting.engine_core.quality.defect_state import ALLOWED_TRANSITIONS
from ..models import (
    QualityStandard, QualityPlan, AcceptanceCriterion, Defect,
    InspectionPlan, InspectionItem, TestPlan, TestCase, Inspection,
    Checklist, ChecklistItem, ChecklistRun, ChecklistResult,
    NonConformanceReport, CorrectivePreventiveAction, AuditFinding, QualityKPISnapshot,
    RootCauseAnalysis
)
from ..models.quality import (
    DEFECT_SEVERITY_CHOICES,DEFECT_TYPE_CHOICES,
    DEFECT_STATUS_CHOICES,DEFECT_FOUND_IN_CHOICES,
    NCR_DISPOSITION_CHOICES, NCR_STATUS_CHOICES

)
from ..common import build_object_history, generate_unique_code
from ..engine_core.quality.acceptance import acceptance_gate
from ..engine_core.quality import defect_state
from ..engine_core.quality.checklist_score import score_run
from ..engine_core.quality.kpis import compute_quality_kpis
from ..stakeholder_feature.notify import dispatch_notification
from ..serializers.quality_serializer import (
    QualityStandardSerializer,
    QualityPlanListSerializer, QualityPlanDetailSerializer, QualityPlanWriteSerializer,
    AcceptanceCriterionSerializer,
    DefectListSerializer, DefectDetailSerializer, DefectWriteSerializer,
    InspectionPlanListSerializer, InspectionPlanDetailSerializer, InspectionPlanWriteSerializer,
    InspectionItemSerializer,
    TestPlanListSerializer, TestPlanDetailSerializer, TestPlanWriteSerializer, TestCaseSerializer,
    InspectionListSerializer, InspectionDetailSerializer, InspectionWriteSerializer,
    ChecklistListSerializer, ChecklistDetailSerializer, ChecklistWriteSerializer, ChecklistItemSerializer,
    ChecklistRunListSerializer, ChecklistRunDetailSerializer,
    NCRListSerializer, NCRDetailSerializer, NCRWriteSerializer,
    CAPAListSerializer, CAPADetailSerializer, CAPAWriteSerializer,
    AuditFindingListSerializer, AuditFindingDetailSerializer, AuditFindingWriteSerializer,
    QualityKPISnapshotSerializer,
)
from snapshot.serializers import CompanyModelSnapshotListSerializer

import logging
from ..common import scope_project_queryset
from ..common import assert_project_in_scope, user_locations_for
logger = logging.getLogger(__name__)

# Entity types an acceptance criterion may attach to (bare model names within the
# planning app); resolved against the planning_and_forecasting ContentType.
ACCEPTANCE_TARGET_MODELS = ('deliverable', 'scopeitem', 'scheduletask', 'milestone')


class _BaseQualityUtils:
    """Shared request/company plumbing + audit + generic-target helpers."""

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

    def _current_employee(self):
        emp_id = getattr(self.request.user, 'employee_id', None)
        if not emp_id:
            return None
        return EmployeeModelSnapshot.objects.filter(employee_id=emp_id).first()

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

    @staticmethod
    def _resolve_target_content_type(entity_type):
        """Resolve a planning-app ContentType for an acceptance-criterion target."""
        if not entity_type:
            raise ValidationError("entity_type is required.")
        model = entity_type.lower()
        if model not in ACCEPTANCE_TARGET_MODELS:
            raise ValidationError(
                f"entity_type must be one of {', '.join(ACCEPTANCE_TARGET_MODELS)}.")
        ct = ContentType.objects.filter(app_label='planning_and_forecasting', model=model).first()
        if not ct:
            raise ValidationError(f"Unknown entity_type '{entity_type}'.")
        return ct


# ===================== QualityStandard =====================
class QualityStandardUtils(_BaseQualityUtils):

    def _get(self, standard_id):
        obj = QualityStandard.objects.filter(pk=standard_id, company__in=self.user_companies).first()
        if not obj:
            raise QualityStandard.DoesNotExist(f"Quality standard {standard_id} not found.")
        return obj

    def fetch(self):
        qs = QualityStandard.objects.select_related('company').filter(company__in=self.user_companies)
        params = self.request.query_params
        company_id = params.get('company_id')
        if company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        for field in ('standard_body', 'is_active'):
            value = params.get(field)
            if value not in (None, '', 'All'):
                qs = qs.filter(**{field: value})
        search = params.get('search')
        if search:
            qs = qs.filter(Q(name__icontains=search.strip()) | Q(code__icontains=search.strip())
                           | Q(reference_no__icontains=search.strip()))
        qs = qs.order_by('company', 'name')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(QualityStandardSerializer(page, many=True).data)

    def detail(self, standard_id):
        return QualityStandardSerializer(self._get(standard_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        serializer = QualityStandardSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        code = payload.get('code') or generate_unique_code(QualityStandard, company, 'QSTD')
        instance = serializer.save(company=company, code=code, created_by=self._current_employee())
        self._log('CREATE', instance, additional_context={'event': 'quality_standard_created'})
        return QualityStandardSerializer(instance).data

    @transaction.atomic
    def update(self, standard_id, payload):
        obj = self._get(standard_id)
        previous = QualityStandardSerializer(obj).data
        serializer = QualityStandardSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, QualityStandardSerializer(instance).data))
        return QualityStandardSerializer(instance).data

    @transaction.atomic
    def delete(self, standard_id):
        obj = self._get(standard_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Quality standard deleted successfully."

    def history(self, standard_id):
        obj = self._get(standard_id)
        return build_object_history(obj, {'id': str(obj.id), 'name': obj.name, 'code': obj.code})


# ===================== QualityPlan =====================
class QualityPlanUtils(_BaseQualityUtils):

    def _get(self, plan_id):
        obj = (QualityPlan.objects.select_related('company', 'owner', 'project', 'program')
               .filter(pk=plan_id, company__in=self.user_companies).first())
        if not obj:
            raise QualityPlan.DoesNotExist(f"Quality plan {plan_id} not found.")
        return obj

    def fetch(self):
        qs = (QualityPlan.objects.select_related('company', 'owner', 'project', 'program')
              .filter(company__in=self.user_companies))
        params = self.request.query_params
        company_id = params.get('company_id')
        if company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        project = params.get('project')
        if project:
            qs = scope_project_queryset(qs, project, self._user_locations)
        for field in ('level', 'status'):
            value = params.get(field)
            if value not in (None, '', 'All'):
                qs = qs.filter(**{field: value})
        search = params.get('search')
        if search:
            qs = qs.filter(Q(title__icontains=search.strip()) | Q(objective__icontains=search.strip()))
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(QualityPlanListSerializer(page, many=True).data)

    def detail(self, plan_id):
        return QualityPlanDetailSerializer(self._get(plan_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        serializer = QualityPlanWriteSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        self._validate_standards(serializer.validated_data.get('standards'), company)
        instance = serializer.save(company=company, created_by=self._current_employee())
        self._log('CREATE', instance, operation=f"Quality plan created ({instance.title})",
                  additional_context={'event': 'quality_plan_created'})
        return QualityPlanDetailSerializer(instance).data

    @transaction.atomic
    def update(self, plan_id, payload):
        obj = self._get(plan_id)
        previous = QualityPlanDetailSerializer(obj).data
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        serializer = QualityPlanWriteSerializer(obj, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        if 'standards' in serializer.validated_data:
            self._validate_standards(serializer.validated_data.get('standards'), obj.company)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, QualityPlanDetailSerializer(instance).data))
        return QualityPlanDetailSerializer(instance).data

    def _validate_standards(self, standards, company):
        """Standards bound to a plan must belong to the plan's company."""
        for std in (standards or []):
            if std.company_id != company.pk:
                raise ValidationError(f"Standard '{std.name}' does not belong to this company.")

    @transaction.atomic
    def delete(self, plan_id):
        obj = self._get(plan_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Quality plan deleted successfully."

    def history(self, plan_id):
        obj = self._get(plan_id)
        return build_object_history(obj, {'id': str(obj.id), 'title': obj.title, 'status': obj.status})


# ===================== AcceptanceCriterion (generic) =====================
class AcceptanceCriterionUtils(_BaseQualityUtils):

    def _get(self, criterion_id):
        obj = AcceptanceCriterion.objects.filter(pk=criterion_id).first()
        if not obj:
            raise AcceptanceCriterion.DoesNotExist(f"Acceptance criterion {criterion_id} not found.")
        self._assert_plan_access(obj)
        return obj

    def _assert_plan_access(self, criterion):
        """Scope-check via the linked quality plan's company when present."""
        plan = criterion.quality_plan
        if plan and plan.company_id not in [c.pk for c in self.user_companies]:
            raise ValidationError("Acceptance criterion is not accessible.")

    def fetch(self):
        params = self.request.query_params
        ct = self._resolve_target_content_type(params.get('entity_type'))
        entity_id = params.get('entity_id')
        if not entity_id:
            raise ValidationError("entity_id is required.")
        qs = (AcceptanceCriterion.objects.select_related('content_type', 'unit', 'verified_by')
              .filter(content_type=ct, object_id=str(entity_id)).order_by('-mandatory', 'created_at'))
        for field in ('status', 'mandatory', 'method'):
            value = params.get(field)
            if value not in (None, '', 'All'):
                qs = qs.filter(**{field: value})
        return AcceptanceCriterionSerializer(qs, many=True).data

    def detail(self, criterion_id):
        return AcceptanceCriterionSerializer(self._get(criterion_id)).data

    @transaction.atomic
    def create(self, payload):
        ct = self._resolve_target_content_type(payload.get('entity_type'))
        entity_id = payload.get('entity_id')
        if not entity_id:
            raise ValidationError("entity_id is required.")
        data = dict(payload)
        plan = None
        if data.get('quality_plan'):
            plan = QualityPlan.objects.filter(pk=data['quality_plan'], company__in=self.user_companies).first()
            if not plan:
                raise ValidationError("quality_plan not found or not accessible.")
        serializer = AcceptanceCriterionSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(
            content_type=ct, object_id=str(entity_id), created_by=self._current_employee(),
        )
        self._log('CREATE', instance, operation="Acceptance criterion added",
                  additional_context={'event': 'acceptance_criterion_created',
                                      'entity_type': payload.get('entity_type'), 'entity_id': str(entity_id)})
        return AcceptanceCriterionSerializer(instance).data

    @transaction.atomic
    def update(self, criterion_id, payload):
        obj = self._get(criterion_id)
        previous = AcceptanceCriterionSerializer(obj).data
        serializer = AcceptanceCriterionSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, AcceptanceCriterionSerializer(instance).data))
        return AcceptanceCriterionSerializer(instance).data

    @transaction.atomic
    def verify(self, criterion_id, payload):
        """Mark a criterion met/not_met with the acting employee + timestamp."""
        obj = self._get(criterion_id)
        status_value = payload.get('status', 'met')
        if status_value not in ('met', 'not_met'):
            raise ValidationError("verify status must be 'met' or 'not_met'.")
        obj.status = status_value
        obj.verified_by = self._current_employee()
        obj.verified_at = now()
        obj.save(update_fields=['status', 'verified_by', 'verified_at', 'updated_at'])
        self._log('UPDATE', obj, operation=f"Acceptance criterion {status_value}",
                  additional_context={'event': 'acceptance_criterion_verified', 'status': status_value})
        return AcceptanceCriterionSerializer(obj).data

    @transaction.atomic
    def waive(self, criterion_id, payload):
        """Waive a criterion (clears the gate); records the acting employee."""
        obj = self._get(criterion_id)
        obj.status = 'waived'
        obj.verified_by = self._current_employee()
        obj.verified_at = now()
        obj.save(update_fields=['status', 'verified_by', 'verified_at', 'updated_at'])
        self._log('UPDATE', obj, operation="Acceptance criterion waived",
                  additional_context={'event': 'acceptance_criterion_waived',
                                      'reason': (payload or {}).get('reason')})
        return AcceptanceCriterionSerializer(obj).data

    @transaction.atomic
    def delete(self, criterion_id):
        obj = self._get(criterion_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Acceptance criterion deleted successfully."

    def gate(self):
        """Read-only acceptance-gate evaluation for an entity (entity_type + entity_id)."""
        params = self.request.query_params
        ct = self._resolve_target_content_type(params.get('entity_type'))
        entity_id = params.get('entity_id')
        if not entity_id:
            raise ValidationError("entity_id is required.")
        criteria = AcceptanceCriterion.objects.filter(content_type=ct, object_id=str(entity_id))
        return acceptance_gate(criteria)

    def history(self, criterion_id):
        obj = self._get(criterion_id)
        return build_object_history(obj, {'id': str(obj.id), 'status': obj.status})


# ===================== Defect register =====================
# Severities that trigger auto-escalation on raise.
ESCALATION_SEVERITIES = {'critical', 'blocker'}
# Bare model names a defect's scope GenericFK may point at.
DEFECT_TARGET_MODELS = ('deliverable', 'scopeitem', 'scheduletask', 'milestone', 'inspection')


def add_content_types(builder, key='contents'):
    """Every ContentType as ``{id, model_name, display_name}``, paged and searchable."""
    def rows(content_types):
        out = []
        for content in content_types:
            model_class = content.model_class()
            out.append({
                'id': content.id,
                'model_name': content.model,  # lowercase name
                'display_name': (model_class._meta.verbose_name.title()
                                 if model_class else content.model.replace('_', ' ').title()),
            })
        return out
    builder.add_page(key, ContentType.objects.order_by('app_label', 'model'), rows, ['model', 'app_label'])


def add_root_causes(builder, company_id, key='rca'):
    builder.add_list(key, RootCauseAnalysis.objects.filter(company__id=company_id).order_by('root_cause'),
                     ['id', 'root_cause'], ['root_cause'])


class DefectUtils(_BaseQualityUtils):

    def _get(self, defect_id):
        obj = (Defect.objects.select_related('company', 'reported_by', 'assigned_to', 'content_type', 'rca')
               .filter(pk=defect_id, company__in=self.user_companies).first())
        if not obj:
            raise Defect.DoesNotExist(f"Defect {defect_id} not found.")
        return obj

    @staticmethod
    def _resolve_scope_content_type(entity_type):
        if entity_type.lower() not in DEFECT_TARGET_MODELS:
            raise ValidationError(f"entity_type must be one of {', '.join(DEFECT_TARGET_MODELS)}.")
        ct = ContentType.objects.filter(app_label='planning_and_forecasting', model=entity_type.lower()).first()
        if not ct:
            raise ValidationError(f"Unknown entity_type '{entity_type}'.")
        return ct
    
    def utils(self):
        """
        MetadataBuilder contract: ``?static=true`` -> choices, transitions and
        ``companies``; ``?contents=true`` -> content types, paged; ``?employees=true`` /
        ``?rca=true`` -> the company of ``?project=<code>`` (or ``company_id``), paged.
        """
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('severity', DEFECT_SEVERITY_CHOICES)
            builder.add_choices('defect_type', DEFECT_TYPE_CHOICES)
            builder.add_choices('defect_found_in', DEFECT_FOUND_IN_CHOICES)
            builder.add_value('allowed_transition', ALLOWED_TRANSITIONS)
            builder.add_companies(self.user_companies)
        if builder.wants('contents'):
            add_content_types(builder)
        if builder.wants('employees'):
            builder.require_project_company('project')
            builder.add_employees('employees', location_scoped=False, active_only=False)
        if builder.wants('rca'):
            add_root_causes(builder, builder.require_project_company('project'))
        return builder.build()

    def fetch(self):
        qs = (Defect.objects.select_related('company', 'assigned_to', 'reported_by')
              .filter(company__in=self.user_companies))
        params = self.request.query_params
        project_code = params.get('project')
        if not project_code:
            raise ValidationError("Project is required")
        company = Project.objects.get(project_code=project_code).project_type.company
        qs = qs.filter(company=company)
        entity_type = params.get('entity_type')
        entity_id = params.get('entity_id')
        if entity_type and entity_id:
            qs = qs.filter(content_type=self._resolve_scope_content_type(entity_type), object_id=str(entity_id))
        for field in ('severity', 'status', 'found_in', 'defect_type'):
            value = params.get(field)
            if value not in (None, '', 'All'):
                qs = qs.filter(**{field: value})
        assigned_to = params.get('assigned_to')
        if assigned_to:
            qs = qs.filter(assigned_to__id=assigned_to)
        search = params.get('search')
        if search:
            qs = qs.filter(Q(title__icontains=search.strip()) | Q(defect_ref__icontains=search.strip())
                           | Q(description__icontains=search.strip()))
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(DefectListSerializer(page, many=True).data)

    def detail(self, defect_id):
        return DefectDetailSerializer(self._get(defect_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        ct = obj_id = None
        entity_type = payload.get('entity_type')
        entity_id = payload.get('entity_id')
        if entity_type and entity_id:
            ct = self._resolve_scope_content_type(entity_type)
            obj_id = str(entity_id)
        data = dict(payload)
        if data.get('rca'):
            self._validate_rca(data['rca'], company)
        serializer = DefectWriteSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        defect_ref = payload.get('defect_ref') or generate_unique_code(Defect, company, 'DEF', field='defect_ref')
        reported_by = serializer.validated_data.get('reported_by') or self._current_employee()
        instance = serializer.save(
            company=company, defect_ref=defect_ref, content_type=ct, object_id=obj_id,
            reported_by=reported_by, created_by=self._current_employee(),
        )
        self._log('CREATE', instance, operation=f"Defect raised ({instance.defect_ref})",
                  additional_context={'event': 'defect_created', 'severity': instance.severity})
        # Critical/blocker defects auto-escalate (best-effort notification).
        if instance.severity in ESCALATION_SEVERITIES:
            self._escalate(instance, reason="raised")
        return DefectDetailSerializer(instance).data

    def _validate_rca(self, rca_id, company):
        from ..models import RootCauseAnalysis
        if not RootCauseAnalysis.objects.filter(pk=rca_id, company=company).exists():
            raise ValidationError("rca not found or not in this company.")

    @transaction.atomic
    def update(self, defect_id, payload):
        obj = self._get(defect_id)
        previous = DefectDetailSerializer(obj).data
        data = dict(payload)
        if data.get('rca'):
            self._validate_rca(data['rca'], obj.company)
        serializer = DefectWriteSerializer(obj, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, DefectDetailSerializer(instance).data))
        return DefectDetailSerializer(instance).data

    @transaction.atomic
    def transition(self, defect_id, payload):
        """Move a defect through its state machine (validated by the pure engine)."""
        obj = self._get(defect_id)
        to_status = payload.get('status')
        if not to_status:
            raise ValidationError("status is required.")
        from_status = obj.status
        try:
            defect_state.validate_transition(from_status, to_status)
        except ValueError as e:
            raise ValidationError(str(e))

        obj.status = to_status
        update_fields = ['status', 'updated_at']
        # Stamp resolution + (re)assignment side-effects.
        if to_status in defect_state.RESOLVED_STATUSES and not obj.resolved_date:
            obj.resolved_date = now().date()
            update_fields.append('resolved_date')
        if to_status == 'reopened':
            obj.resolved_date = None
            update_fields.append('resolved_date')
        assigned_to = payload.get('assigned_to')
        if to_status == 'assigned' and assigned_to:
            obj.assigned_to = EmployeeModelSnapshot.objects.filter(pk=assigned_to).first()
            update_fields.append('assigned_to')
        obj.save(update_fields=update_fields)
        self._log('UPDATE', obj, operation=f"Defect {from_status}→{to_status}",
                  additional_context={'event': 'defect_transition', 'from': from_status, 'to': to_status,
                                      'comment': (payload or {}).get('comment')})
        # Re-escalate a critical defect that is reopened.
        if to_status == 'reopened' and obj.severity in ESCALATION_SEVERITIES:
            self._escalate(obj, reason="reopened")
        return DefectDetailSerializer(obj).data

    def _escalate(self, defect, reason="raised"):
        """Best-effort notification to the owner of a critical/blocker defect."""
        recipient = defect.assigned_to or defect.reported_by
        if not recipient:
            return
        link = (f"project-management/quality-planning/defects/{defect.pk}"
                f"?company_id={defect.company_id}")
        dispatch_notification(
            recipient_employee=recipient,
            title=f"{defect.get_severity_display()} defect {reason}: {defect.defect_ref}",
            body=defect.title,
            category='escalation',
            link=link,
            content_object=defect,
        )

    @transaction.atomic
    def delete(self, defect_id):
        obj = self._get(defect_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Defect deleted successfully."

    def history(self, defect_id):
        obj = self._get(defect_id)
        return build_object_history(obj, {'id': str(obj.id), 'defect_ref': obj.defect_ref,
                                          'title': obj.title, 'status': obj.status})


# ===================== Inspection planning =====================
class InspectionPlanUtils(_BaseQualityUtils):

    def _get(self, plan_id):
        obj = (InspectionPlan.objects.select_related('company', 'owner', 'standard', 'quality_plan', 'content_type')
               .filter(pk=plan_id, company__in=self.user_companies).first())
        if not obj:
            raise InspectionPlan.DoesNotExist(f"Inspection plan {plan_id} not found.")
        return obj

    def fetch(self):
        qs = (InspectionPlan.objects.select_related('company', 'owner', 'standard')
              .filter(company__in=self.user_companies))
        params = self.request.query_params
        company_id = params.get('company_id')
        if company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        entity_type, entity_id = params.get('entity_type'), params.get('entity_id')
        if entity_type and entity_id:
            qs = qs.filter(content_type=self._resolve_target_content_type(entity_type), object_id=str(entity_id))
        value = params.get('inspection_type')
        if value not in (None, '', 'All'):
            qs = qs.filter(inspection_type=value)
        search = params.get('search')
        if search:
            qs = qs.filter(Q(title__icontains=search.strip()))
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(InspectionPlanListSerializer(page, many=True).data)

    def detail(self, plan_id):
        return InspectionPlanDetailSerializer(self._get(plan_id)).data

    def _scope(self, payload):
        entity_type, entity_id = payload.get('entity_type'), payload.get('entity_id')
        if entity_type and entity_id:
            return self._resolve_target_content_type(entity_type), str(entity_id)
        return None, None

    def _validate_refs(self, validated, company):
        std = validated.get('standard')
        if std and std.company_id != company.pk:
            raise ValidationError("standard does not belong to this company.")
        qp = validated.get('quality_plan')
        if qp and qp.company_id != company.pk:
            raise ValidationError("quality_plan does not belong to this company.")

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        ct, oid = self._scope(payload)
        serializer = InspectionPlanWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        self._validate_refs(serializer.validated_data, company)
        instance = serializer.save(company=company, content_type=ct, object_id=oid,
                                   created_by=self._current_employee())
        self._log('CREATE', instance, operation=f"Inspection plan created ({instance.title})",
                  additional_context={'event': 'inspection_plan_created'})
        return InspectionPlanDetailSerializer(instance).data

    @transaction.atomic
    def update(self, plan_id, payload):
        obj = self._get(plan_id)
        previous = InspectionPlanDetailSerializer(obj).data
        serializer = InspectionPlanWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        self._validate_refs(serializer.validated_data, obj.company)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, InspectionPlanDetailSerializer(instance).data))
        return InspectionPlanDetailSerializer(instance).data

    @transaction.atomic
    def delete(self, plan_id):
        obj = self._get(plan_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Inspection plan deleted successfully."

    # ---- items ----
    def fetch_items(self, plan_id):
        plan = self._get(plan_id)
        return InspectionItemSerializer(plan.items.all(), many=True).data

    @transaction.atomic
    def add_item(self, plan_id, payload):
        plan = self._get(plan_id)
        serializer = InspectionItemSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(plan=plan)
        self._log('UPDATE', plan, operation="Inspection item added",
                  additional_context={'event': 'inspection_item_added', 'item_id': str(instance.id)})
        return InspectionItemSerializer(instance).data

    @transaction.atomic
    def update_item(self, item_id, payload):
        item = InspectionItem.objects.filter(pk=item_id, plan__company__in=self.user_companies).first()
        if not item:
            raise InspectionItem.DoesNotExist(f"Inspection item {item_id} not found.")
        serializer = InspectionItemSerializer(item, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', item.plan, operation="Inspection item updated",
                  additional_context={'event': 'inspection_item_updated', 'item_id': str(item.id)})
        return InspectionItemSerializer(instance).data

    @transaction.atomic
    def delete_item(self, item_id):
        item = InspectionItem.objects.filter(pk=item_id, plan__company__in=self.user_companies).first()
        if not item:
            raise InspectionItem.DoesNotExist(f"Inspection item {item_id} not found.")
        plan = item.plan
        item.delete()
        self._log('UPDATE', plan, operation="Inspection item deleted",
                  additional_context={'event': 'inspection_item_deleted'})
        return "Inspection item deleted successfully."

    def history(self, plan_id):
        obj = self._get(plan_id)
        return build_object_history(obj, {'id': str(obj.id), 'title': obj.title})


# ===================== Test planning =====================
class TestPlanUtils(_BaseQualityUtils):

    def _get(self, plan_id):
        obj = (TestPlan.objects.select_related('company', 'owner', 'quality_plan', 'content_type')
               .filter(pk=plan_id, company__in=self.user_companies).first())
        if not obj:
            raise TestPlan.DoesNotExist(f"Test plan {plan_id} not found.")
        return obj

    def fetch(self):
        qs = TestPlan.objects.select_related('company', 'owner').filter(company__in=self.user_companies)
        params = self.request.query_params
        company_id = params.get('company_id')
        if company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        entity_type, entity_id = params.get('entity_type'), params.get('entity_id')
        if entity_type and entity_id:
            qs = qs.filter(content_type=self._resolve_target_content_type(entity_type), object_id=str(entity_id))
        value = params.get('test_type')
        if value not in (None, '', 'All'):
            qs = qs.filter(test_type=value)
        search = params.get('search')
        if search:
            qs = qs.filter(Q(title__icontains=search.strip()))
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(TestPlanListSerializer(page, many=True).data)

    def detail(self, plan_id):
        return TestPlanDetailSerializer(self._get(plan_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        entity_type, entity_id = payload.get('entity_type'), payload.get('entity_id')
        ct = self._resolve_target_content_type(entity_type) if (entity_type and entity_id) else None
        oid = str(entity_id) if (entity_type and entity_id) else None
        serializer = TestPlanWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        qp = serializer.validated_data.get('quality_plan')
        if qp and qp.company_id != company.pk:
            raise ValidationError("quality_plan does not belong to this company.")
        instance = serializer.save(company=company, content_type=ct, object_id=oid,
                                   created_by=self._current_employee())
        self._log('CREATE', instance, operation=f"Test plan created ({instance.title})",
                  additional_context={'event': 'test_plan_created'})
        return TestPlanDetailSerializer(instance).data

    @transaction.atomic
    def update(self, plan_id, payload):
        obj = self._get(plan_id)
        previous = TestPlanDetailSerializer(obj).data
        serializer = TestPlanWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, TestPlanDetailSerializer(instance).data))
        return TestPlanDetailSerializer(instance).data

    @transaction.atomic
    def delete(self, plan_id):
        obj = self._get(plan_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Test plan deleted successfully."

    # ---- cases ----
    def fetch_cases(self, plan_id):
        plan = self._get(plan_id)
        return TestCaseSerializer(plan.cases.all(), many=True).data

    @transaction.atomic
    def add_case(self, plan_id, payload):
        plan = self._get(plan_id)
        data = dict(payload)
        if not data.get('code'):
            data['code'] = f"TC-{str(plan.cases.count() + 1).zfill(3)}"
        serializer = TestCaseSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(test_plan=plan)
        self._log('UPDATE', plan, operation="Test case added",
                  additional_context={'event': 'test_case_added', 'case_id': str(instance.id)})
        return TestCaseSerializer(instance).data

    @transaction.atomic
    def update_case(self, case_id, payload):
        case = TestCase.objects.filter(pk=case_id, test_plan__company__in=self.user_companies).first()
        if not case:
            raise TestCase.DoesNotExist(f"Test case {case_id} not found.")
        serializer = TestCaseSerializer(case, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', case.test_plan, operation="Test case updated",
                  additional_context={'event': 'test_case_updated', 'case_id': str(case.id)})
        return TestCaseSerializer(instance).data

    @transaction.atomic
    def delete_case(self, case_id):
        case = TestCase.objects.filter(pk=case_id, test_plan__company__in=self.user_companies).first()
        if not case:
            raise TestCase.DoesNotExist(f"Test case {case_id} not found.")
        plan = case.test_plan
        case.delete()
        self._log('UPDATE', plan, operation="Test case deleted",
                  additional_context={'event': 'test_case_deleted'})
        return "Test case deleted successfully."

    def history(self, plan_id):
        obj = self._get(plan_id)
        return build_object_history(obj, {'id': str(obj.id), 'title': obj.title})


# ===================== Inspection execution =====================
# Inspection results that count as a failure (auto-defect trigger).
INSPECTION_FAIL_RESULTS = {'rejected', 'rework'}
# Module default for failure→defect (configurable per-request via `auto_defect`).
AUTO_DEFECT_ON_FAILURE = True


class InspectionUtils(_BaseQualityUtils):

    def _get(self, inspection_id):
        obj = (Inspection.objects.select_related('company', 'inspector', 'inspection_plan', 'content_type')
               .filter(pk=inspection_id, company__in=self.user_companies).first())
        if not obj:
            raise Inspection.DoesNotExist(f"Inspection {inspection_id} not found.")
        return obj

    @staticmethod
    def _resolve_qc(linked_qc_ref):
        """Best-effort lookup of the inventory QCInspection by UUID; advisory, never raises."""
        if not linked_qc_ref:
            return None
        try:
            from inventory_management.quality_control.models import QCInspection
            qc = QCInspection.objects.filter(pk=linked_qc_ref).first()
            if qc:
                return {'qc_no': qc.qc_no, 'status': qc.status}
        except Exception as e:  # pragma: no cover - defensive
            logger.warning(f"linked_qc_ref resolve skipped for {linked_qc_ref}: {e}")
        return None

    def fetch(self):
        qs = (Inspection.objects.select_related('company', 'inspector', 'inspection_plan')
              .filter(company__in=self.user_companies))
        params = self.request.query_params
        company_id = params.get('company_id')
        if company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        entity_type, entity_id = params.get('entity_type'), params.get('entity_id')
        if entity_type and entity_id:
            qs = qs.filter(content_type=self._resolve_target_content_type(entity_type), object_id=str(entity_id))
        plan = params.get('inspection_plan')
        if plan:
            qs = qs.filter(inspection_plan__id=plan)
        value = params.get('result')
        if value not in (None, '', 'All'):
            qs = qs.filter(result=value)
        qs = qs.order_by('-inspection_date', '-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(InspectionListSerializer(page, many=True).data)

    def detail(self, inspection_id):
        data = InspectionDetailSerializer(self._get(inspection_id)).data
        data['linked_qc'] = self._resolve_qc(data.get('linked_qc_ref'))
        return data

    def _scope(self, payload, plan):
        """Scope target: explicit entity_type/entity_id, else inherit the plan's scope."""
        entity_type, entity_id = payload.get('entity_type'), payload.get('entity_id')
        if entity_type and entity_id:
            return self._resolve_target_content_type(entity_type), str(entity_id)
        if plan and plan.content_type_id:
            return plan.content_type, plan.object_id
        return None, None

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        serializer = InspectionWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        plan = serializer.validated_data.get('inspection_plan')
        if plan and plan.company_id != company.pk:
            raise ValidationError("inspection_plan does not belong to this company.")
        ct, oid = self._scope(payload, plan)
        inspector = serializer.validated_data.get('inspector') or self._current_employee()
        instance = serializer.save(company=company, content_type=ct, object_id=oid,
                                   inspector=inspector, created_by=self._current_employee())
        self._log('CREATE', instance, operation=f"Inspection recorded ({instance.result})",
                  additional_context={'event': 'inspection_created', 'result': instance.result})
        defect = self._maybe_spawn_defect(instance, payload)
        data = InspectionDetailSerializer(instance).data
        data['linked_qc'] = self._resolve_qc(instance.linked_qc_ref)
        if defect:
            data['spawned_defect'] = {'id': str(defect.id), 'defect_ref': defect.defect_ref}
        return data

    @transaction.atomic
    def update(self, inspection_id, payload):
        obj = self._get(inspection_id)
        was_failing = obj.result in INSPECTION_FAIL_RESULTS
        previous = InspectionDetailSerializer(obj).data
        serializer = InspectionWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, InspectionDetailSerializer(instance).data))
        # Newly-failing result spawns a defect (once).
        if not was_failing and instance.result in INSPECTION_FAIL_RESULTS:
            self._maybe_spawn_defect(instance, payload)
        return InspectionDetailSerializer(instance).data

    def _maybe_spawn_defect(self, inspection, payload):
        """Create a Defect for a failed inspection (configurable; default ON)."""
        if inspection.result not in INSPECTION_FAIL_RESULTS:
            return None
        auto = payload.get('auto_defect')
        enabled = AUTO_DEFECT_ON_FAILURE if auto is None else str(auto).lower() not in ('false', '0', 'no')
        if not enabled:
            return None
        ct = ContentType.objects.get_for_model(Inspection)
        severity = payload.get('defect_severity') or ('major' if inspection.result == 'rejected' else 'minor')
        defect_ref = generate_unique_code(Defect, inspection.company, 'DEF', field='defect_ref')
        title = f"Inspection {inspection.get_result_display()}"
        if inspection.inspection_plan_id:
            title = f"{inspection.inspection_plan.title}: {inspection.get_result_display()}"
        defect = Defect.objects.create(
            company=inspection.company, defect_ref=defect_ref,
            content_type=ct, object_id=str(inspection.pk),
            title=title, description=inspection.remarks or '',
            severity=severity, defect_type='workmanship', found_in='inspection',
            reported_by=inspection.inspector, created_by=self._current_employee(),
        )
        self._log('CREATE', defect, operation=f"Defect auto-raised from inspection ({defect.defect_ref})",
                  additional_context={'event': 'defect_from_inspection', 'inspection': str(inspection.pk),
                                      'result': inspection.result})
        if severity in ('critical', 'blocker') and defect.reported_by:
            dispatch_notification(
                recipient_employee=defect.reported_by,
                title=f"{defect.get_severity_display()} defect raised: {defect.defect_ref}",
                body=defect.title, category='escalation', content_object=defect,
            )
        return defect

    @transaction.atomic
    def delete(self, inspection_id):
        obj = self._get(inspection_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Inspection deleted successfully."

    def history(self, inspection_id):
        obj = self._get(inspection_id)
        return build_object_history(obj, {'id': str(obj.id), 'result': obj.result})


# ===================== Checklists (templates + execution) =====================
class ChecklistUtils(_BaseQualityUtils):

    def _get(self, checklist_id):
        obj = (Checklist.objects.select_related('company')
               .filter(pk=checklist_id, company__in=self.user_companies).first())
        if not obj:
            raise Checklist.DoesNotExist(f"Checklist {checklist_id} not found.")
        return obj

    def fetch(self):
        qs = Checklist.objects.select_related('company').filter(company__in=self.user_companies)
        params = self.request.query_params
        company_id = params.get('company_id')
        if company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        for field in ('checklist_kind', 'is_template'):
            value = params.get(field)
            if value not in (None, '', 'All'):
                qs = qs.filter(**{field: value})
        search = params.get('search')
        if search:
            qs = qs.filter(Q(name__icontains=search.strip()) | Q(category__icontains=search.strip()))
        qs = qs.order_by('company', 'name')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(ChecklistListSerializer(page, many=True).data)

    def detail(self, checklist_id):
        return ChecklistDetailSerializer(self._get(checklist_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        serializer = ChecklistWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(company=company, created_by=self._current_employee())
        self._log('CREATE', instance, operation=f"Checklist created ({instance.name})",
                  additional_context={'event': 'checklist_created'})
        return ChecklistDetailSerializer(instance).data

    @transaction.atomic
    def update(self, checklist_id, payload):
        obj = self._get(checklist_id)
        previous = ChecklistDetailSerializer(obj).data
        serializer = ChecklistWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, ChecklistDetailSerializer(instance).data))
        return ChecklistDetailSerializer(instance).data

    @transaction.atomic
    def delete(self, checklist_id):
        obj = self._get(checklist_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Checklist deleted successfully."

    # ---- items ----
    def fetch_items(self, checklist_id):
        checklist = self._get(checklist_id)
        return ChecklistItemSerializer(checklist.items.all(), many=True).data

    @transaction.atomic
    def add_item(self, checklist_id, payload):
        checklist = self._get(checklist_id)
        serializer = ChecklistItemSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(checklist=checklist)
        self._log('UPDATE', checklist, operation="Checklist item added",
                  additional_context={'event': 'checklist_item_added', 'item_id': str(instance.id)})
        return ChecklistItemSerializer(instance).data

    @transaction.atomic
    def update_item(self, item_id, payload):
        item = ChecklistItem.objects.filter(pk=item_id, checklist__company__in=self.user_companies).first()
        if not item:
            raise ChecklistItem.DoesNotExist(f"Checklist item {item_id} not found.")
        serializer = ChecklistItemSerializer(item, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', item.checklist, operation="Checklist item updated",
                  additional_context={'event': 'checklist_item_updated', 'item_id': str(item.id)})
        return ChecklistItemSerializer(instance).data

    @transaction.atomic
    def delete_item(self, item_id):
        item = ChecklistItem.objects.filter(pk=item_id, checklist__company__in=self.user_companies).first()
        if not item:
            raise ChecklistItem.DoesNotExist(f"Checklist item {item_id} not found.")
        checklist = item.checklist
        item.delete()
        self._log('UPDATE', checklist, operation="Checklist item deleted",
                  additional_context={'event': 'checklist_item_deleted'})
        return "Checklist item deleted successfully."

    # ---- execution ----
    @transaction.atomic
    def run(self, checklist_id, payload):
        """Execute a checklist: score it (pure engine), persist run + results, optional auto-defect."""
        checklist = self._get(checklist_id)
        items = list(checklist.items.all())
        if not items:
            raise ValidationError("Checklist has no items to run.")

        # Build outcomes keyed by item id, validating each answered item belongs to the checklist.
        valid_ids = {str(i.id) for i in items}
        answers = payload.get('results') or []
        if not answers:
            raise ValidationError("results are required to run a checklist.")
        outcomes = {}
        by_item = {}
        for ans in answers:
            item_id = str(ans.get('item'))
            if item_id not in valid_ids:
                raise ValidationError(f"Result references item {item_id} not in this checklist.")
            outcomes[item_id] = bool(ans.get('passed', True))
            by_item[item_id] = ans

        scored = score_run(items, outcomes)

        ct = oid = None
        entity_type, entity_id = payload.get('entity_type'), payload.get('entity_id')
        if entity_type and entity_id:
            ct = self._resolve_target_content_type(entity_type)
            oid = str(entity_id)

        run = ChecklistRun.objects.create(
            company=checklist.company, checklist=checklist, content_type=ct, object_id=oid,
            run_by=self._current_employee(), result=scored['result'], score=scored['score'],
            notes=payload.get('notes'),
        )
        ChecklistResult.objects.bulk_create([
            ChecklistResult(
                run=run, item_id=item_id, response=by_item[item_id].get('response'),
                passed=outcomes[item_id], comment=by_item[item_id].get('comment'),
                evidence_ref=by_item[item_id].get('evidence_ref'),
            ) for item_id in outcomes
        ])
        self._log('GENERATE', run, operation="Checklist executed",
                  additional_context={'event': 'checklist_run', 'result': scored['result'],
                                      'score': str(scored['score'])})

        defect = None
        if scored['result'] == 'fail':
            defect = self._maybe_spawn_defect(run, checklist, scored, payload)

        data = ChecklistRunDetailSerializer(run).data
        data['scoring'] = {k: (str(v) if k == 'score' else v) for k, v in scored.items()}
        if defect:
            data['spawned_defect'] = {'id': str(defect.id), 'defect_ref': defect.defect_ref}
        return data

    def _maybe_spawn_defect(self, run, checklist, scored, payload):
        """A failed checklist run raises a Defect (found_in='review'); configurable, default ON."""
        auto = payload.get('auto_defect')
        enabled = True if auto is None else str(auto).lower() not in ('false', '0', 'no')
        if not enabled:
            return None
        ct = ContentType.objects.get_for_model(ChecklistRun)
        severity = payload.get('defect_severity') or 'major'
        defect_ref = generate_unique_code(Defect, run.company, 'DEF', field='defect_ref')
        defect = Defect.objects.create(
            company=run.company, defect_ref=defect_ref, content_type=ct, object_id=str(run.pk),
            title=f"Checklist failed: {checklist.name}",
            description=f"{len(scored['mandatory_failed'])} mandatory item(s) failed (score {scored['score']}).",
            severity=severity, defect_type='process', found_in='review',
            reported_by=run.run_by, created_by=self._current_employee(),
        )
        self._log('CREATE', defect, operation=f"Defect auto-raised from checklist ({defect.defect_ref})",
                  additional_context={'event': 'defect_from_checklist', 'run': str(run.pk)})
        return defect

    def fetch_runs(self, checklist_id):
        checklist = self._get(checklist_id)
        qs = checklist.runs.select_related('checklist', 'run_by').all()
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(ChecklistRunListSerializer(page, many=True).data)

    def get_run(self, run_id):
        run = ChecklistRun.objects.filter(pk=run_id, company__in=self.user_companies).first()
        if not run:
            raise ChecklistRun.DoesNotExist(f"Checklist run {run_id} not found.")
        return ChecklistRunDetailSerializer(run).data

    def history(self, checklist_id):
        obj = self._get(checklist_id)
        return build_object_history(obj, {'id': str(obj.id), 'name': obj.name})


# ===================== Non-Conformance Report (NCR) =====================
# Severities for which an RCA is required before closing a major NCR.
NCR_RCA_REQUIRED_SEVERITIES = {'major', 'critical', 'blocker'}
# Dispositions that require a follow-up CAPA.
NCR_CAPA_DISPOSITIONS = {'rework', 'repair'}


class NCRUtils(_BaseQualityUtils):

    def __init__(self, request):
        super().__init__(request)
        self.erp_signatory_approval_utils = ERPSignatoryApprovalUtils(request)

    def _get(self, ncr_id):
        obj = (NonConformanceReport.objects.select_related('company', 'raised_by', 'standard', 'rca', 'linked_defect')
               .filter(pk=ncr_id, company__in=self.user_companies).first())
        if not obj:
            raise NonConformanceReport.DoesNotExist(f"NCR {ncr_id} not found.")
        return obj

    def _has_rca(self, ncr):
        if ncr.rca_id:
            return True
        ct = ContentType.objects.get_for_model(NonConformanceReport)
        from ..models import RootCauseAnalysis
        return RootCauseAnalysis.objects.filter(content_type=ct, object_id=str(ncr.pk)).exists()
    
    def utils(self):
        """
        MetadataBuilder contract: ``?static=true`` -> choices and ``companies``;
        ``?contents=true`` -> content types, paged; ``?quality_standard=true`` /
        ``?rca=true`` / ``?defects=true`` -> the company of ``?project_code=<code>``, paged.
        """
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_companies(self.user_companies)
            builder.add_choices('severity', DEFECT_SEVERITY_CHOICES)
            builder.add_choices('disposition_choice', NCR_DISPOSITION_CHOICES)
        if builder.wants('contents'):
            add_content_types(builder)
        if builder.wants('quality_standard'):
            builder.add_list('quality_standard',
                             QualityStandard.objects.filter(company__id=builder.require_project_company('project_code'))
                             .order_by('code'),
                             ['id', 'code', 'name'], ['code', 'name'])
        if builder.wants('rca'):
            add_root_causes(builder, builder.require_project_company('project_code'))
        if builder.wants('defects'):
            builder.add_list('defects',
                             Defect.objects.filter(company__id=builder.require_project_company('project_code'))
                             .order_by('-created_at'),
                             ['id', 'title'], ['title'])
        return builder.build()

    def fetch(self):
        qs = (NonConformanceReport.objects.select_related('company', 'raised_by')
              .filter(company__in=self.user_companies))
        params = self.request.query_params
        project_code = params.get('project')
        if not project_code:
            raise ValidationError("Project is required")
        company = Project.objects.get(project_code=project_code).project_type.company
        qs = qs.filter(company=company)
        entity_type, entity_id = params.get('entity_type'), params.get('entity_id')
        if entity_type and entity_id:
            qs = qs.filter(content_type=self._resolve_target_content_type(entity_type), object_id=str(entity_id))
        for field in ('status', 'severity', 'disposition'):
            value = params.get(field)
            if value not in (None, '', 'All'):
                qs = qs.filter(**{field: value})
        search = params.get('search')
        if search:
            qs = qs.filter(Q(ncr_ref__icontains=search.strip()) | Q(description__icontains=search.strip()))
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(NCRListSerializer(page, many=True).data)

    def detail(self, ncr_id):
        return NCRDetailSerializer(self._get(ncr_id),context={'request':self.request}).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        ct = oid = None
        entity_type, entity_id = payload.get('entity_type'), payload.get('entity_id')
        if entity_type and entity_id:
            ct = self._resolve_target_content_type(entity_type)
            oid = str(entity_id)
        serializer = NCRWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        ncr_ref = payload.get('ncr_ref') or generate_unique_code(NonConformanceReport, company, 'NCR', field='ncr_ref')
        raised_by = serializer.validated_data.get('raised_by') or self._current_employee()
        instance = serializer.save(company=company, ncr_ref=ncr_ref, content_type=ct, object_id=oid,
                                   raised_by=raised_by, created_by=self._current_employee())
        self._log('CREATE', instance, operation=f"NCR raised ({instance.ncr_ref})",
                  additional_context={'event': 'ncr_created', 'severity': instance.severity})
        return NCRDetailSerializer(instance,context={'request':self.request}).data

    @transaction.atomic
    def update(self, ncr_id, payload):
        obj = self._get(ncr_id)
        if obj.status in ('closed', 'void'):
            raise ValidationError(f"NCR is {obj.status}; it cannot be edited.")
        previous = NCRDetailSerializer(obj,context={'request':self.request}).data
        serializer = NCRWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, NCRDetailSerializer(instance,context={'request':self.request}).data))
        return NCRDetailSerializer(instance,context={'request':self.request}).data

    @transaction.atomic
    def submit_disposition(self, ncr_id, payload):
        """Set the proposed disposition and route it through the signatory engine."""
        ncr = self._get(ncr_id)
        disposition = payload.get('disposition')
        if not disposition:
            raise ValidationError("disposition is required.")
        if disposition not in dict(NonConformanceReport._meta.get_field('disposition').choices):
            raise ValidationError("Invalid disposition.")
        if ncr.status not in ('open', 'under_review'):
            raise ValidationError(f"NCR disposition cannot be submitted from status '{ncr.status}'.")

        content_type = SystemManager._get_content_type("NonConformanceReport")
        try:
            engine = ERPSignatoryEngine.objects.get(company=ncr.company, task_content_type=content_type)
        except ERPSignatoryEngine.DoesNotExist:
            raise ValidationError("No signatory engine is configured for NCR disposition for this company.")

        ncr.disposition = disposition
        ncr.status = 'under_review'
        ncr.save(update_fields=['disposition', 'status', 'updated_at'])

        has_previous_approvals = ERPSignatoryApproval.all_objects.filter(
            task_content_type=content_type, task_object_id=str(ncr.pk),
        ).exists()
        if has_previous_approvals:
            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            title = f'Non Conformance Report Approval Required: {ncr.ncr_ref}'
            description = f'Non Conformance Report "{ncr.ncr_ref}" requires approval.'
            ERPSignatoryApproval.reset_all_approvals(ncr)
            ERPSignatoryApproval.notify_current_layer(ncr, title, description, model_name)
        else:
            self.erp_signatory_approval_utils.create_approvals_for_task({
                'signatory_engine_id': engine.pk,
                'task_object_id': ncr.pk,
                'model_name': 'NonConformanceReport',
            })

        self._log('UPDATE', ncr, operation="NCR disposition submitted for approval",
                  additional_context={'event': 'ncr_disposition_submitted', 'disposition': disposition})
        return {'ncr_id': str(ncr.pk), 'status': ncr.status,
                'approval_status': ERPSignatoryApproval.get_task_status(ncr)}
    
    @staticmethod
    def _notify_requester(instance, notified_by, model_name, title, description):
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
        link = path_template.format(id=instance.pk, company_id=company_snapshot.id)
        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': notified_by.employee_id,
            'company_id': notified_by.company_reference_id,
            'link': link,
            'title': title,
            'description': description,
        })

    @transaction.atomic
    def close(self, ncr_id, payload):
        """Close an NCR. Major+ severities require an RCA first (configurable)."""
        ncr = self._get(ncr_id)
        if ncr.status in ('closed', 'void'):
            raise ValidationError(f"NCR is already {ncr.status}.")
        if ncr.severity in NCR_RCA_REQUIRED_SEVERITIES and not self._has_rca(ncr):
            raise ValidationError(
                f"A {ncr.severity} NCR requires a root-cause analysis before it can be closed.")
        ncr.status = 'closed'
        ncr.closed_by = self._current_employee()
        ncr.closed_at = now()
        ncr.save(update_fields=['status', 'closed_by', 'closed_at', 'updated_at'])
        self._log('UPDATE', ncr, operation="NCR closed",
                  additional_context={'event': 'ncr_closed', 'disposition': ncr.disposition})
        return {'ncr_id': str(ncr.pk), 'status': ncr.status,
                'prompt_lesson': ncr.severity in NCR_RCA_REQUIRED_SEVERITIES}

    @transaction.atomic
    def delete(self, ncr_id):
        obj = self._get(ncr_id)
        self._log('DELETE', obj)
        obj.delete()
        return "NCR deleted successfully."

    def history(self, ncr_id):
        obj = self._get(ncr_id)
        return build_object_history(obj, {'id': str(obj.id), 'ncr_ref': obj.ncr_ref, 'status': obj.status})

    # ---- signatory post-resolution hooks (system-triggered) ----

    @staticmethod
    def get_main_status(task_object_id):
        ncr = NonConformanceReport.objects.get(pk=task_object_id)
        return ncr.status.lower()

    @staticmethod
    @transaction.atomic
    def post_disposition_approval(ncr_id):
        ncr = NonConformanceReport.objects.filter(pk=ncr_id).first()
        if not ncr:
            return
        # Rework/repair dispositions need a CAPA before closure.
        ncr.status = 'capa_pending' if ncr.disposition in NCR_CAPA_DISPOSITIONS else 'disposition_approved'
        ncr.save(update_fields=['status', 'updated_at'])
        NCRUtils._notify_requester(
            ncr, ncr.created_by, 'Non Conformance Report',
            title=f'Non Conformance Report Approved: {ncr.ncr_ref}',
            description=f'Non Conformance Report: "{ncr.ncr_ref}" has been approved.',
        )

    @staticmethod
    @transaction.atomic
    def post_disposition_rejection(ncr_id):
        ncr = NonConformanceReport.objects.filter(pk=ncr_id).first()
        if not ncr:
            return
        ncr.status = 'open'
        ncr.save(update_fields=['status', 'updated_at'])
        NCRUtils._notify_requester(
            ncr, ncr.created_by, 'Non Conformance Report',
            title=f'Non Conformance Report Rejected: {ncr.ncr_ref}',
            description=f'Non Conformance Report: "{ncr.ncr_ref}" has been rejected.',
        )


# ===================== Corrective/Preventive Action (CAPA) =====================
class CAPAUtils(_BaseQualityUtils):

    SOURCE_MODELS = ('nonconformancereport', 'defect', 'risk', 'auditfinding')

    def _get(self, capa_id):
        obj = (CorrectivePreventiveAction.objects.select_related('company', 'owner', 'root_cause_ref')
               .filter(pk=capa_id, company__in=self.user_companies).first())
        if not obj:
            raise CorrectivePreventiveAction.DoesNotExist(f"CAPA {capa_id} not found.")
        return obj

    def _resolve_source(self, source_type):
        st = (source_type or '').lower()
        if st not in self.SOURCE_MODELS:
            raise ValidationError(f"source_type must be one of {', '.join(self.SOURCE_MODELS)}.")
        # NCR/Defect/AuditFinding live in the planning app; Risk too.
        ct = ContentType.objects.filter(app_label='planning_and_forecasting', model=st).first()
        if not ct:
            raise ValidationError(f"Unknown source_type '{source_type}'.")
        return ct

    def fetch(self):
        qs = (CorrectivePreventiveAction.objects.select_related('company', 'owner')
              .filter(company__in=self.user_companies))
        params = self.request.query_params
        company_id = params.get('company_id')
        if company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        source_type, source_id = params.get('source_type'), params.get('source_id')
        if source_type and source_id:
            qs = qs.filter(content_type=self._resolve_source(source_type), object_id=str(source_id))
        for field in ('action_kind', 'status', 'effectiveness_result'):
            value = params.get(field)
            if value not in (None, '', 'All'):
                qs = qs.filter(**{field: value})
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(CAPAListSerializer(page, many=True).data)

    def detail(self, capa_id):
        return CAPADetailSerializer(self._get(capa_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        ct = oid = None
        source_type, source_id = payload.get('source_type'), payload.get('source_id')
        if source_type and source_id:
            ct = self._resolve_source(source_type)
            oid = str(source_id)
        serializer = CAPAWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        capa_ref = payload.get('capa_ref') or generate_unique_code(CorrectivePreventiveAction, company, 'CAPA', field='capa_ref')
        instance = serializer.save(company=company, capa_ref=capa_ref, content_type=ct, object_id=oid,
                                   created_by=self._current_employee())
        self._log('CREATE', instance, operation=f"CAPA created ({instance.capa_ref})",
                  additional_context={'event': 'capa_created', 'action_kind': instance.action_kind})
        return CAPADetailSerializer(instance).data

    @transaction.atomic
    def update(self, capa_id, payload):
        obj = self._get(capa_id)
        previous = CAPADetailSerializer(obj).data
        serializer = CAPAWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, CAPADetailSerializer(instance).data))
        return CAPADetailSerializer(instance).data

    @transaction.atomic
    def verify_effectiveness(self, capa_id, payload):
        """Record the effectiveness check; an 'effective' result verifies the CAPA."""
        capa = self._get(capa_id)
        result = payload.get('effectiveness_result')
        if result not in ('effective', 'ineffective', 'pending'):
            raise ValidationError("effectiveness_result must be effective / ineffective / pending.")
        capa.effectiveness_result = result
        if payload.get('effectiveness_check') is not None:
            capa.effectiveness_check = payload.get('effectiveness_check')
        capa.verified_by = self._current_employee()
        capa.verified_at = now()
        if result == 'effective':
            capa.status = 'verified'
        capa.save(update_fields=['effectiveness_result', 'effectiveness_check', 'verified_by',
                                 'verified_at', 'status', 'updated_at'])
        self._log('UPDATE', capa, operation="CAPA effectiveness verified",
                  additional_context={'event': 'capa_effectiveness', 'effectiveness': result})
        return CAPADetailSerializer(capa).data

    @transaction.atomic
    def delete(self, capa_id):
        obj = self._get(capa_id)
        self._log('DELETE', obj)
        obj.delete()
        return "CAPA deleted successfully."

    def history(self, capa_id):
        obj = self._get(capa_id)
        return build_object_history(obj, {'id': str(obj.id), 'capa_ref': obj.capa_ref, 'status': obj.status})


# ===================== Audit Finding =====================
class AuditFindingUtils(_BaseQualityUtils):

    def __init__(self, request):
        super().__init__(request)
        self.erp_signatory_approval_utils = ERPSignatoryApprovalUtils(request)

    def _get(self, finding_id):
        obj = (AuditFinding.objects.select_related('company', 'owner', 'standard', 'linked_capa')
               .filter(pk=finding_id, company__in=self.user_companies).first())
        if not obj:
            raise AuditFinding.DoesNotExist(f"Audit finding {finding_id} not found.")
        return obj

    def fetch(self):
        qs = AuditFinding.objects.select_related('company', 'owner').filter(company__in=self.user_companies)
        params = self.request.query_params
        company_id = params.get('company_id')
        if company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        for field in ('status', 'finding_type'):
            value = params.get(field)
            if value not in (None, '', 'All'):
                qs = qs.filter(**{field: value})
        search = params.get('search')
        if search:
            qs = qs.filter(Q(finding_ref__icontains=search.strip()) | Q(audit_title__icontains=search.strip())
                           | Q(finding__icontains=search.strip()))
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(AuditFindingListSerializer(page, many=True).data)

    def detail(self, finding_id):
        return AuditFindingDetailSerializer(self._get(finding_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        ct = oid = None
        entity_type, entity_id = payload.get('entity_type'), payload.get('entity_id')
        if entity_type and entity_id:
            ct = self._resolve_target_content_type(entity_type)
            oid = str(entity_id)
        serializer = AuditFindingWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        finding_ref = payload.get('finding_ref') or generate_unique_code(AuditFinding, company, 'AF', field='finding_ref')
        instance = serializer.save(company=company, finding_ref=finding_ref, content_type=ct, object_id=oid,
                                   created_by=self._current_employee())
        self._log('CREATE', instance, operation=f"Audit finding logged ({instance.finding_ref})",
                  additional_context={'event': 'audit_finding_created', 'finding_type': instance.finding_type})
        return AuditFindingDetailSerializer(instance).data

    @transaction.atomic
    def update(self, finding_id, payload):
        obj = self._get(finding_id)
        previous = AuditFindingDetailSerializer(obj).data
        serializer = AuditFindingWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, AuditFindingDetailSerializer(instance).data))
        return AuditFindingDetailSerializer(instance).data

    @transaction.atomic
    def submit(self, finding_id, payload=None):
        """Route a finding's action/closure through the signatory engine."""
        finding = self._get(finding_id)
        if finding.status in ('closed', 'void'):
            raise ValidationError(f"Audit finding is {finding.status}.")
        content_type = SystemManager._get_content_type("AuditFinding")
        try:
            engine = ERPSignatoryEngine.objects.get(company=finding.company, task_content_type=content_type)
        except ERPSignatoryEngine.DoesNotExist:
            raise ValidationError("No signatory engine is configured for Audit Finding for this company.")
        finding.status = 'in_progress'
        finding.save(update_fields=['status', 'updated_at'])
        self.erp_signatory_approval_utils.create_approvals_for_task({
            'signatory_engine_id': engine.pk,
            'task_object_id': finding.pk,
            'model_name': 'AuditFinding',
        })
        self._log('UPDATE', finding, operation="Audit finding submitted for approval",
                  additional_context={'event': 'audit_finding_submitted'})
        return {'finding_id': str(finding.pk), 'status': finding.status,
                'approval_status': ERPSignatoryApproval.get_task_status(finding)}

    @transaction.atomic
    def delete(self, finding_id):
        obj = self._get(finding_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Audit finding deleted successfully."

    def history(self, finding_id):
        obj = self._get(finding_id)
        return build_object_history(obj, {'id': str(obj.id), 'finding_ref': obj.finding_ref, 'status': obj.status})

    # ---- signatory post-resolution hooks (system-triggered) ----
    @staticmethod
    @transaction.atomic
    def post_finding_approval(finding_id):
        finding = AuditFinding.objects.filter(pk=finding_id).first()
        if not finding:
            return
        finding.status = 'closed'
        finding.save(update_fields=['status', 'updated_at'])

    @staticmethod
    @transaction.atomic
    def post_finding_rejection(finding_id):
        finding = AuditFinding.objects.filter(pk=finding_id).first()
        if not finding:
            return
        finding.status = 'open'
        finding.save(update_fields=['status', 'updated_at'])


# ===================== Quality KPIs (materialised read model) =====================
class QualityKPIUtils(_BaseQualityUtils):

    # Inspection results that count as a "pass".
    INSPECTION_PASS_RESULTS = ('accepted', 'accepted_with_remarks')

    @staticmethod
    def _gather_counts(company, project, as_of):
        """
        Gather raw counts for the KPI engine. Company-scoped, as-of-dated; material
        QC pass-rate is rolled up *by project* via the inventory requisition chain
        when a project is given (the clean project linkage we have). Static so the
        Celery task can reuse it without a request.
        """
        defects = Defect.objects.filter(company=company, created_at__date__lte=as_of)
        total_defects = defects.count()
        open_defects = defects.filter(status__in=defect_state.OPEN_STATUSES).count()
        critical_defects = defects.filter(status__in=defect_state.OPEN_STATUSES,
                                          severity__in=('critical', 'blocker')).count()

        ncrs = NonConformanceReport.objects.filter(company=company, created_at__date__lte=as_of)
        ncr_count = ncrs.count()
        ncr_closed = ncrs.filter(status='closed').count()
        conc = ncrs.aggregate(total=Sum('cost_of_nonconformance'))['total'] or 0

        capas = CorrectivePreventiveAction.objects.filter(company=company, created_at__date__lte=as_of)
        capa_count = capas.count()
        capa_closed = capas.filter(status__in=('verified', 'closed')).count()

        insp = Inspection.objects.filter(company=company, created_at__date__lte=as_of)
        insp_total = insp.count()
        insp_passed = insp.filter(result__in=QualityKPIUtils.INSPECTION_PASS_RESULTS).count()
        rework_count = insp.filter(result='rework').count()

        material_total, material_passed = QualityKPIUtils._material_qc(project)

        return {
            'total_defects': total_defects, 'open_defects': open_defects, 'critical_defects': critical_defects,
            'ncr_count': ncr_count, 'ncr_closed': ncr_closed,
            'capa_count': capa_count, 'capa_closed': capa_closed,
            'inspections_total': insp_total, 'inspections_passed': insp_passed,
            'inspections_first_pass': insp_passed, 'rework_count': rework_count,
            'material_total': material_total, 'material_passed': material_passed,
            'cost_of_nonconformance': conc,
        }

    @staticmethod
    def _material_qc(project):
        """Material QC rolled up by project from inventory (best-effort, advisory)."""
        if not project:
            return 0, 0
        try:
            from inventory_management.quality_control.models import QCInspection
            qs = QCInspection.objects.filter(
                grn__purchase_order__requisition__requisition_no__project=project)
            return qs.count(), qs.filter(status='APPROVED').count()
        except Exception as e:  # pragma: no cover - defensive
            logger.warning(f"Material QC rollup skipped for project {getattr(project, 'pk', project)}: {e}")
            return 0, 0

    def _resolve_optional_project(self, ref):
        if not ref:
            return None
        return self._resolve_project(ref)

    @transaction.atomic
    def compute(self, payload):
        """Compute + persist a QualityKPISnapshot for a company (+ optional project) as-of a date."""
        company = self._resolve_company(payload)
        project = self._resolve_optional_project(payload.get('project'))
        as_of = payload.get('as_of') or localdate()  # local (Asia/Dhaka), matches created_at__date
        counts = self._gather_counts(company, project, as_of)
        kpis = compute_quality_kpis(counts)
        snapshot, _ = QualityKPISnapshot.objects.update_or_create(
            company=company, project=project, as_of_date=as_of, defaults=kpis,
        )
        self._log('GENERATE', snapshot, operation="Quality KPIs computed",
                  additional_context={'event': 'quality_kpi_snapshot', 'as_of': str(as_of)})
        data = QualityKPISnapshotSerializer(snapshot).data
        data['raw_counts'] = counts
        return data

    def fetch(self):
        qs = QualityKPISnapshot.objects.select_related('company', 'project').filter(company__in=self.user_companies)
        params = self.request.query_params
        company_id = params.get('company_id')
        if company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        project = params.get('project')
        if project:
            qs = scope_project_queryset(qs, project, self._user_locations)
        as_of = params.get('as_of')
        if as_of:
            qs = qs.filter(as_of_date=as_of)
        qs = qs.order_by('-as_of_date')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(QualityKPISnapshotSerializer(page, many=True).data)

    def cost_of_nonconformance(self):
        """Read-only CoNC exposure surface for Phase 3 / dashboards — never writes budget."""
        params = self.request.query_params
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError("company_id is required.")
        self._require_company(company_id)
        qs = NonConformanceReport.objects.filter(company__id=company_id)
        project = params.get('project')
        # CoNC is company-scoped; project filter applies only where NCR carries a scope.
        total = qs.aggregate(total=Sum('cost_of_nonconformance'))['total'] or 0
        by_severity = {row['severity']: row['c']
                       for row in qs.values('severity').annotate(c=Count('id'))}
        return {'company_id': company_id, 'project': project,
                'cost_of_nonconformance_total': str(total), 'ncr_count_by_severity': by_severity,
                'read_only': True}