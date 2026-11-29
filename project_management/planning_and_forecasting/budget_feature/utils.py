"""
Phase 3 · Part 1 — Budget authoring service layer.

Thin ViewSets delegate here. Holds the business logic for project budgets,
versions (draft authoring + revision deep-clone), categories, lines (with FX +
tax computation) and cost/profit-center allocations. Approval/freeze are wired
in Part 2; the version model already carries the signatory contract.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max, Q, Sum
from django.utils.timezone import now
from django.utils.text import capfirst

from audit.mixins import AuditLogMixin
from project_management.planning_and_forecasting.models.schedule_core import ProjectSchedule
from snapshot.models import CompanyModelSnapShot,EmployeeModelSnapshot
from sync_consumer.utils import HRMServiceClient
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval, NOTIFICATION_APPROVAL_LINK_DICT
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from project_management.budgeting_and_estimation.models import BOQBudgetingLine,BOQBudgetingHeader,BOQBudgetVersion
from project_management.models import Project
from cost_center.models import CostCenter
from accounting.models import FxRate,CompanyAccountingConfig,Account,Currency
from accounting.tax_management.models import SALES_TAX_TYPES, TaxCode
from inventory_management.models import UnitOfMeasure

from ..models import (
    ProjectBudget, BudgetVersion, BudgetCategory, BudgetLine, BudgetCostCenterAllocation,
    BudgetActualLink, BudgetVariance, CashflowPlan, CashflowBucket, RollingForecast,ScheduleTask,
    ScopeItem
)
from ..models.budget import COST_NATURE_CHOICES,COST_TYPE_CHOICES
from ..common import build_object_history, generate_unique_code
from ..engine_core.budget.rollup import compute_line_amounts, rollup_lines
from ..engine_core.budget.variance import compute_variance_rows
from ..engine_core.budget.cashflow import time_phase_costs
from ..engine_core.budget.forecast import rolling_forecast
from ..engine_core.wip.methods import revised_estimate, WIP_METHODS
from ..serializers.budget_serializer import (
    ProjectBudgetListSerializer, ProjectBudgetDetailSerializer, ProjectBudgetWriteSerializer,
    BudgetVersionListSerializer, BudgetVersionDetailSerializer, BudgetVersionWriteSerializer,
    BudgetCategorySerializer, BudgetLineSerializer, BudgetLineWriteSerializer,
    BudgetAllocationSerializer, BudgetActualLinkSerializer, BudgetVarianceSerializer,
    CashflowPlanSerializer, RollingForecastSerializer,
)
from snapshot.serializers import CompanyModelSnapshotListSerializer

import logging
from ..common import assert_project_in_scope, user_locations_for
from ..common import scope_project_queryset
logger = logging.getLogger(__name__)

EDITABLE_VERSION_STATUSES = {'draft'}

# Default category seed (cost_nature, code, name).
DEFAULT_CATEGORIES = [
    ('opex', 'LAB', 'Labor'),
    ('opex', 'EQP', 'Equipment'),
    ('opex', 'PRC', 'Procurement / Materials'),
    ('opex', 'SUB', 'Subcontract'),
    ('opex', 'OPR', 'Operational'),
    ('opex', 'OVH', 'Overhead'),
    ('opex', 'CTG', 'Contingency'),
    ('opex', 'TAX', 'Taxes / VAT'),
]


class _BaseBudgetUtils:
    """Shared request/company plumbing + budget helpers."""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company, self.user_companies = self.user_access_service_utils.get_user_company()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def _log(self, action, instance, **kwargs):
        self.audit_logger.log_action(request=self.request, action=action, instance=instance, **kwargs)

    def _changes(self, old, new):
        return self.audit_logger._get_changes(old_data=old, new_data=new)

    # ---- company / project resolution ----
    def _require_company(self, company_id):
        if not company_id:
            raise ValidationError("Company ID is required")
        SystemManager._check_user_company_permission(self.user_companies, company_id)

    def _project_company(self, project):
        return getattr(getattr(project, 'project_type', None), 'company', None)

    @property
    def _user_locations(self):
        """Caller's locations, resolved once per utils instance (None = system context)."""
        if not hasattr(self, '_user_locations_cache'):
            self._user_locations_cache = user_locations_for(self.request)
        return self._user_locations_cache

    def _check_project_access(self, project):
        assert_project_in_scope(project, self.user_companies, self._user_locations)

    def _resolve_project(self, ref):
        if not ref:
            raise ValidationError("project is required")
        project = (Project.objects.select_related('project_type__company')
                   .filter(Q(pk=ref) | Q(project_code=ref)).first())
        if not project:
            raise ValidationError(f"Project {ref} not found.")
        self._check_project_access(project)
        return project

    # ---- FX ----
    def _resolve_fx(self, company, from_currency, to_currency, override=None):
        """Snapshot the txn→base rate: explicit override > FxRate table > same-currency/1."""
        if from_currency and to_currency and from_currency.pk == to_currency.pk:
            return Decimal('1')
        if override is not None:
            try:
                ov = Decimal(str(override))
                if ov and ov != Decimal('1'):
                    return ov
            except (TypeError, ValueError):
                pass
        if from_currency and to_currency:
            fx = (FxRate.objects.filter(company=company, from_currency=from_currency, to_currency=to_currency)
                  .order_by('-date').first())
            if fx:
                return fx.rate
        try:
            return Decimal(str(override)) if override else Decimal('1')
        except (TypeError, ValueError):
            return Decimal('1')

    # ---- version rollup ----
    def _recompute_version(self, version):
        lines = version.lines.all().values('planned_amount_base', 'tax_amount', 'cost_type', 'cost_nature')
        result = rollup_lines(lines, version.contingency_amount)
        version.total_planned_cost = result['total_planned_cost']
        version.save(update_fields=['total_planned_cost', 'updated_at'])
        return result


# ===================== ProjectBudget =====================
class BudgetUtils(_BaseBudgetUtils):

    def _get(self, budget_id):
        obj = SystemManager.validate_user_access(
            ProjectBudget, budget_id, self.user_companies, {"company__in": self.user_companies})
        if not obj:
            raise ProjectBudget.DoesNotExist(f"Project budget {budget_id} not found.")
        return obj
    
    def utils(self):
        """MetadataBuilder contract: ``?static=true`` -> choices and ``companies``."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('status', ProjectBudget.STATUS_CHOICES)
            builder.add_choices('version_type', BudgetVersion.VERSION_TYPE_CHOICES)
            builder.add_choices('budget_class_choice', ProjectBudget.BUDGET_CLASS_CHOICES)
            builder.add_companies(self.user_companies)
        return builder.build()

    def fetch(self):
        qs = ProjectBudget.objects.select_related('project', 'company', 'base_currency')

        company_id = self.request.query_params.get('company_id')
        project = self.request.query_params.get('project')
        
        self._require_company(company_id)
        qs = qs.filter(company__id=company_id)

        if project:
            qs = scope_project_queryset(qs, project, self._user_locations)

        status = self.request.query_params.get('status')
        if status and status != 'All':
            qs = qs.filter(status=status)

        search = self.request.query_params.get('search')
        if search:
            qs = qs.filter(Q(title__icontains=search.strip()) | Q(code__icontains=search.strip()))

        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(ProjectBudgetListSerializer(page, many=True).data)
    
    def get_budget_by_project(self, project_id):
        """
        The project's budget, or ``None`` when it has none yet.

        Two bugs lived here. The queryset was scoped to neither company nor
        location -- alone among the per-project reads -- so any project code
        returned that project's budget whoever asked. And a missing budget was
        serialized anyway: ``Serializer(None).data`` is a dict of empty
        defaults, which reaches the client as a truthy object, so the workspace
        rendered an Edit/Delete/History bar over a budget that does not exist
        instead of offering to create one.
        """
        qs = ProjectBudget.objects.select_related('project', 'company', 'base_currency')
        qs = qs.filter(company__in=self.user_companies)
        budget = scope_project_queryset(qs, project_id, self._user_locations).last()
        return ProjectBudgetDetailSerializer(budget).data if budget else None

    def detail(self, budget_id):
        return ProjectBudgetDetailSerializer(self._get(budget_id)).data

    @transaction.atomic
    def create(self, payload):
        project = self._resolve_project(payload.get('project'))
        company = self._project_company(project)
        if not company:
            raise ValidationError("Could not resolve the company for this project.")
        data = dict(payload)
        data['project'] = project.pk
        serializer = ProjectBudgetWriteSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        code = payload.get('code') or generate_unique_code(ProjectBudget, company, 'BUD')
        instance = serializer.save(company=company, code=code)
        self._log('CREATE', instance, additional_context={'event': 'project_budget_created'})

        # Auto-create the first working version (draft).
        version = BudgetVersion.objects.create(
            budget=instance, version_no=1, version_type='original', status='draft',
            is_current=True, created_by=None,
        )
        self._log('CREATE', version, operation="Initial budget version created",
                  additional_context={'event': 'budget_version_created', 'version_no': 1})
        return ProjectBudgetDetailSerializer(instance).data

    @transaction.atomic
    def update(self, budget_id, payload):
        obj = self._get(budget_id)
        previous = ProjectBudgetDetailSerializer(obj).data
        serializer = ProjectBudgetWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, ProjectBudgetDetailSerializer(instance).data))
        return ProjectBudgetDetailSerializer(instance).data

    @transaction.atomic
    def delete(self, budget_id):
        obj = self._get(budget_id)
        if obj.versions.exclude(status='draft').exists():
            raise ValidationError("Cannot delete a budget that has submitted/approved versions.")
        self._log('DELETE', obj)
        obj.delete()
        return "Project budget deleted successfully."

    def history(self, budget_id):
        obj = self._get(budget_id)
        return build_object_history(obj, {
            'budget_id': str(obj.id), 'title': obj.title, 'code': obj.code, 'status': obj.status,
        })


# ===================== BudgetVersion =====================
class BudgetVersionUtils(_BaseBudgetUtils):

    def __init__(self, request):
        super().__init__(request)
        self.erp_signatory_approval_utils = ERPSignatoryApprovalUtils(request)

    def utils(self):
        """MetadataBuilder contract: ``?static=true`` / ``?cost_center=true`` / ``?departments=true`` (``company_id``)."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('version_type', BudgetVersion.VERSION_TYPE_CHOICES)
            builder.add_companies(self.user_companies)
        if builder.wants('cost_center'):
            builder.add_list('cost_center',
                             CostCenter.objects.filter(company__id=builder.require_company()).order_by('cost_center_name'),
                             ['id', 'cost_center_name'], ['cost_center_name'])
        if builder.wants('departments'):
            builder.add_departments('departments')
        return builder.build()

    def _get(self, version_id):
        version = (BudgetVersion.objects.select_related('budget__company', 'budget__base_currency')
                   .filter(pk=version_id, budget__company__in=self.user_companies).first())
        if not version:
            raise BudgetVersion.DoesNotExist(f"Budget version {version_id} not found.")
        return version

    def _get_budget(self, budget_id):
        budget = ProjectBudget.objects.filter(pk=budget_id, company__in=self.user_companies).first()
        if not budget:
            raise ValidationError("Budget not found or not accessible.")
        return budget

    def _set_current(self, budget, version):
        BudgetVersion.objects.filter(budget=budget).exclude(pk=version.pk).update(is_current=False)
        if not version.is_current:
            version.is_current = True
            version.save(update_fields=['is_current', 'updated_at'])

    def fetch(self):
        budget_id = self.request.query_params.get('budget')
        if not budget_id:
            raise ValidationError("budget is required")
        budget = self._get_budget(budget_id)
        qs = budget.versions.all().order_by('-version_no')
        return BudgetVersionListSerializer(qs, many=True).data

    def detail(self, version_id):
        return BudgetVersionDetailSerializer(self._get(version_id),context={'request':self.request}).data

    @transaction.atomic
    def create(self, payload):
        budget = self._get_budget(payload.get('budget'))
        next_no = (budget.versions.aggregate(m=Max('version_no'))['m'] or 0) + 1
        serializer = BudgetVersionWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(version_no=next_no, status='draft', is_current=True)
        self._set_current(budget, instance)
        self._log('CREATE', instance, additional_context={'event': 'budget_version_created', 'version_no': next_no})
        return BudgetVersionDetailSerializer(instance,context={'request':self.request}).data

    @transaction.atomic
    def update(self, version_id, payload):
        version = self._get(version_id)
        if version.status not in EDITABLE_VERSION_STATUSES:
            raise ValidationError(f"Budget version can only be edited in draft (current status: {version.status}).")
        previous = BudgetVersionDetailSerializer(version,context={'request':self.request}).data
        serializer = BudgetVersionWriteSerializer(version, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._recompute_version(instance)  # contingency may have changed
        self._log('UPDATE', instance, changes=self._changes(previous, BudgetVersionDetailSerializer(instance,context={'request':self.request}).data))
        return BudgetVersionDetailSerializer(instance,context={'request':self.request}).data

    @transaction.atomic
    def delete(self, version_id):
        version = self._get(version_id)
        if version.status not in EDITABLE_VERSION_STATUSES:
            raise ValidationError("Only draft budget versions can be deleted.")
        if version.budget.versions.count() <= 1:
            raise ValidationError("A budget must keep at least one version.")
        self._log('DELETE', version)
        version.delete()
        return "Budget version deleted successfully."

    @transaction.atomic
    def create_revision(self, version_id):
        """Deep-clone a version's lines into a new draft revision (parent linkage)."""
        source = self._get(version_id)
        budget = source.budget
        next_no = (budget.versions.aggregate(m=Max('version_no'))['m'] or 0) + 1
        revision = BudgetVersion.objects.create(
            budget=budget, version_no=next_no, version_type='revised', status='draft',
            description=source.description, contingency_amount=source.contingency_amount,
            parent_version=source, is_current=True,
        )
        for line in source.lines.all():
            line.pk = None
            line.id = None
            line.version = revision
            line._state.adding = True
            line.save()
        self._set_current(budget, revision)
        self._recompute_version(revision)
        self._log('CREATE', revision, operation="Budget revision created",
                  additional_context={'event': 'budget_revision', 'parent': str(source.pk), 'version_no': next_no})
        return BudgetVersionDetailSerializer(revision,context={'request':self.request}).data

    def rollup(self, version_id):
        version = self._get(version_id)
        return self._recompute_version(version)

    # ---- approval workflow (signatory engine) ----
    @transaction.atomic
    def submit(self, version_id):
        version = self._get(version_id)
        if version.status != 'draft':
            raise ValidationError(f"Only draft versions can be submitted (current status: {version.status}).")
        if not version.lines.exists():
            raise ValidationError("Add at least one budget line before submitting.")

        company = version.budget.company
        content_type = SystemManager._get_content_type("BudgetVersion")
        try:
            engine = ERPSignatoryEngine.objects.get(company=company, task_content_type=content_type)
        except ERPSignatoryEngine.DoesNotExist:
            raise ValidationError("No signatory engine is configured for Budget Version approvals for this company.")

        version.status = 'submitted'
        version.save(update_fields=['status', 'updated_at'])

        has_previous_approvals = ERPSignatoryApproval.all_objects.filter(
            task_content_type=content_type, task_object_id=str(version.pk),
        ).exists()
        if has_previous_approvals:
            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            title = f'Budget Version Approval Required: {version.budget.title} (v{version.version_no})'
            description = f'Budget Version "{version.budget.title}" (v{version.version_no}) requires approval.'
            ERPSignatoryApproval.reset_all_approvals(version)
            ERPSignatoryApproval.notify_current_layer(version, title, description, model_name)
        else:
            self.erp_signatory_approval_utils.create_approvals_for_task({
                'signatory_engine_id': engine.pk,
                'task_object_id': version.pk,
                'model_name': 'BudgetVersion',
            })
        self._log('UPDATE', version, operation="Submitted for approval",
                  additional_context={'event': 'budget_version_submitted'})
        return {
            'version_id': str(version.pk), 'status': version.status,
            'approval_status': ERPSignatoryApproval.get_task_status(version),
        }

    @transaction.atomic
    def freeze(self, version_id):
        version = self._get(version_id)
        if version.status != 'approved':
            raise ValidationError(f"Only approved versions can be frozen as baseline (current status: {version.status}).")
        # Exactly one baseline per budget.
        BudgetVersion.objects.filter(budget=version.budget, is_baseline=True).exclude(pk=version.pk).update(is_baseline=False)
        version.is_baseline = True
        version.status = 'frozen'
        version.frozen_at = now()
        version.save(update_fields=['is_baseline', 'status', 'frozen_at', 'updated_at'])
        if version.budget.status == 'draft':
            version.budget.status = 'active'
            version.budget.save(update_fields=['status', 'updated_at'])
        self._log('UPDATE', version, operation="Budget baseline frozen",
                  additional_context={'event': 'budget_freeze', 'version_no': version.version_no})
        return BudgetVersionDetailSerializer(version,context={'request':self.request}).data

    # ---- signatory post-resolution hooks (system-triggered) ----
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
        link = path_template.format(project_code=instance.budget.project.project_code, id=instance.pk)
        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': notified_by.employee_id,
            'company_id': notified_by.company_reference_id,
            'link': link,
            'title': title,
            'description': description,
        })

    @staticmethod
    def get_main_status(task_object_id):
        budget_version = BudgetVersion.objects.get(pk=task_object_id)
        return budget_version.status.lower()

    @staticmethod
    @transaction.atomic
    def post_budget_approval(version_id):
        version = BudgetVersion.objects.select_related('budget__project', 'created_by').filter(pk=version_id).first()
        if not version:
            return
        version.status = 'approved'
        version.approved_at = now()
        version.save(update_fields=['status', 'approved_at', 'updated_at'])
        # Phase 8: a budget approval moves project cost health — invalidate the cockpit.
        try:
            from ..dashboard_feature.refresh import enqueue_refresh
            enqueue_refresh('project', version.budget.project.project_code)
        except Exception:  # pragma: no cover - best-effort, never blocks approval
            pass
        BudgetVersionUtils._notify_requester(
            version, version.created_by, 'Budget Version',
            title=f'Budget Version Approved: {version.budget.title} (v{version.version_no})',
            description=f'Budget Version "{version.budget.title}" (v{version.version_no}) has been approved.',
        )

    @staticmethod
    @transaction.atomic
    def post_budget_rejection(version_id):
        """On rejection: mark rejected and auto-open a new draft revision (deep clone) for rework."""
        version = BudgetVersion.objects.select_related('budget', 'created_by').filter(pk=version_id).first()
        if not version:
            return
        version.status = 'rejected'
        version.is_current = False
        version.save(update_fields=['status', 'is_current', 'updated_at'])
        BudgetVersionUtils._notify_requester(
            version, version.created_by, 'Budget Version',
            title=f'Budget Version Rejected: {version.budget.title} (v{version.version_no})',
            description=f'Budget Version "{version.budget.title}" (v{version.version_no}) has been rejected. '
                        f'Please review and resubmit.',
        )

        budget = version.budget
        # Don't pile up drafts if a newer one already exists.
        if BudgetVersion.objects.filter(budget=budget, status='draft', version_no__gt=version.version_no).exists():
            return
        next_no = (budget.versions.aggregate(m=Max('version_no'))['m'] or 0) + 1
        revision = BudgetVersion.objects.create(
            budget=budget, version_no=next_no, version_type='revised', status='draft',
            description=version.description, contingency_amount=version.contingency_amount,
            parent_version=version, is_current=True,
        )
        for line in version.lines.all():
            line.pk = None
            line.id = None
            line.version = revision
            line._state.adding = True
            line.save()
        BudgetVersion.objects.filter(budget=budget).exclude(pk=revision.pk).update(is_current=False)
        lines = revision.lines.all().values('planned_amount_base', 'tax_amount', 'cost_type', 'cost_nature')
        revision.total_planned_cost = rollup_lines(lines, revision.contingency_amount)['total_planned_cost']
        revision.save(update_fields=['total_planned_cost', 'updated_at'])

    def history(self, version_id):
        version = self._get(version_id)
        return build_object_history(version, {
            'version_id': str(version.id), 'version_no': version.version_no, 'status': version.status,
        })

    # ---- allocations ----
    def fetch_allocations(self, version_id):
        version = self._get(version_id)
        return BudgetAllocationSerializer(version.allocations.all(), many=True).data

    @transaction.atomic
    def set_allocations(self, version_id, payload):
        version = self._get(version_id)
        if version.status not in EDITABLE_VERSION_STATUSES:
            raise ValidationError("Allocations can only be changed while the version is in draft.")
        rows = payload.get('allocations')
        if not isinstance(rows, list) or not rows:
            raise ValidationError("allocations must be a non-empty list.")

        total_pct = Decimal('0')
        cleaned = []
        for row in rows:
            try:
                pct = Decimal(str(row.get('allocation_pct', 0)))
            except (TypeError, ValueError):
                raise ValidationError("allocation_pct must be numeric.")
            if not (row.get('cost_center') or row.get('profit_center') or row.get('department_ref')):
                raise ValidationError("Each allocation must target a cost center, profit center or department.")
            total_pct += pct
            cleaned.append((row, pct))

        if abs(total_pct - Decimal('100')) > Decimal('0.01'):
            raise ValidationError(f"Allocations must sum to 100% (got {total_pct}%).")

        version.allocations.all().delete()
        total_base = version.total_planned_cost or Decimal('0')
        created = []
        for row, pct in cleaned:
            amount = (total_base * pct / Decimal('100')).quantize(Decimal('0.001'))
            created.append(BudgetCostCenterAllocation.objects.create(
                version=version,
                cost_center_id=row.get('cost_center'),
                profit_center_id=row.get('profit_center'),
                department_ref=row.get('department_ref'),
                allocation_pct=pct,
                amount_base=amount,
            ))
        self._log('UPDATE', version, operation="Cost/profit-center allocations set",
                  additional_context={'event': 'budget_allocations_set', 'count': len(created)})
        return BudgetAllocationSerializer(created, many=True).data


# ===================== BudgetLine =====================
class BudgetLineUtils(_BaseBudgetUtils):

    def utils(self):
        """
        MetadataBuilder contract: ``?static=true`` -> choices and ``companies``; one
        flag per paged block. ``scope_item``, ``boq_budget_lines`` and
        ``project_schedule`` are the project's (``?project=<code>``); ``cost_center``,
        ``budget_categories``, ``departments``, ``boq_budgeting_header``, ``accounts``,
        ``tax_codes``, ``uom`` and ``currency`` are its company's.
        ``boq_budgeting_versions`` needs ``boq_budgeting_header_id`` and
        ``schedule_task`` needs ``project_schedule_id``.
        """
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('cost_nature', COST_NATURE_CHOICES)
            builder.add_choices('cost_type', COST_TYPE_CHOICES)
            builder.add_companies(self.user_companies)

        project_keys = ('scope_item', 'boq_budget_lines', 'project_schedule')
        company_keys = ('cost_center', 'budget_categories', 'departments', 'boq_budgeting_header',
                        'accounts', 'tax_codes', 'uom', 'currency')
        if any(builder.wants(k) for k in project_keys + company_keys):
            builder.required_param('project', 'Project')
            company_id = builder.require_project_company('project')
            project_code = builder.project_code
        if builder.wants('scope_item'):
            builder.add_list('scope_item',
                             ScopeItem.objects.filter(scope_baseline__project__project_code=project_code).order_by('code'),
                             ['id', 'code', 'name'], ['code', 'name'])
        if builder.wants('boq_budget_lines'):
            builder.add_list('boq_budget_lines',
                             BOQBudgetingLine.objects.filter(
                                 boq_budgeting_header__boq_header_line__boq_header__project__project_code=project_code)
                             .order_by('boq_item__name'),
                             ['id', 'boq_item_type', 'boq_item__sku', 'boq_item__name'], ['boq_item__sku', 'boq_item__name'])
        if builder.wants('project_schedule'):
            builder.add_list('project_schedule',
                             ProjectSchedule.objects.filter(project__project_code=project_code).order_by('title'),
                             ['id', 'title'], ['title'])
        if builder.wants('cost_center'):
            builder.add_list('cost_center', CostCenter.objects.filter(company__id=company_id).order_by('cost_center_name'),
                             ['id', 'cost_center_name'], ['cost_center_name'])
        if builder.wants('budget_categories'):
            builder.add_list('budget_categories', BudgetCategory.objects.filter(company__id=company_id).order_by('code'),
                             ['id', 'code', 'name'], ['code', 'name'])
        if builder.wants('departments'):
            builder.add_departments('departments')
        if builder.wants('boq_budgeting_header'):
            builder.add_list('boq_budgeting_header',
                             BOQBudgetingHeader.objects.filter(
                                 boq_header_line__boq_header__project__project_type__company__id=company_id)
                             .order_by('title'),
                             ['id', 'title', 'status'], ['title'])
        if builder.wants('accounts'):
            builder.add_posting_accounts('accounts')
        if builder.wants('tax_codes'):
            builder.add_tax_code('tax_codes', queryset=TaxCode.objects.filter(company__id=company_id)
                                 .exclude(tax_type__in=SALES_TAX_TYPES))
        if builder.wants('uom'):
            builder.add_list('uom', UnitOfMeasure.objects.filter(company__id=company_id).order_by('name'),
                             ['id', 'symbol', 'name'], ['symbol', 'name'])
        if builder.wants('currency'):
            builder.add_list('currency', Currency.objects.filter(company__id=company_id).order_by('code'),
                             ['id', 'code', 'name'], ['code', 'name'])
        if builder.wants('boq_budgeting_versions'):
            builder.add_list('boq_budgeting_versions',
                             BOQBudgetVersion.objects.filter(
                                 budget_header__id=builder.required_param('boq_budgeting_header_id', 'BOQ budgeting header'))
                             .order_by('-version_no'),
                             ['id', 'version_no', 'version_status'])
        if builder.wants('schedule_task'):
            builder.add_list('schedule_task',
                             ScheduleTask.objects.filter(
                                 schedule__id=builder.required_param('project_schedule_id', 'Project schedule'))
                             .order_by('wbs_code', 'task_name'),
                             ['id', 'task_name'], ['task_name', 'wbs_code'])
        return builder.build()

    def _get_version(self, version_id, *, require_draft=False):
        version = (BudgetVersion.objects.select_related('budget__company', 'budget__base_currency')
                   .filter(pk=version_id, budget__company__in=self.user_companies).first())
        if not version:
            raise ValidationError("Budget version not found or not accessible.")
        if require_draft and version.status not in EDITABLE_VERSION_STATUSES:
            raise ValidationError(f"Lines can only be changed while the version is in draft (status: {version.status}).")
        return version

    def _get(self, line_id):
        line = (BudgetLine.objects.select_related('version__budget__company', 'version__budget__base_currency',
                                                  'currency', 'tax_code')
                .filter(pk=line_id, version__budget__company__in=self.user_companies).first())
        if not line:
            raise BudgetLine.DoesNotExist(f"Budget line {line_id} not found.")
        return line

    def _apply_amounts(self, line, fx_override=None):
        budget = line.version.budget
        base_currency = budget.base_currency
        txn_currency = line.currency or base_currency
        fx = self._resolve_fx(budget.company, txn_currency, base_currency, fx_override)
        tax_rate = line.tax_code.rate if line.tax_code_id else Decimal('0')
        recoverable = line.tax_code.is_recoverable if line.tax_code_id else False
        amounts = compute_line_amounts(line.quantity, line.unit_rate, fx, tax_rate, recoverable)
        line.fx_rate = fx
        line.planned_amount = amounts['planned_amount']
        line.planned_amount_base = amounts['planned_amount_base']
        line.tax_amount = amounts['tax_amount']
        line.vat_amount = amounts['vat_amount']

    def fetch(self, version_id):
        version = self._get_version(version_id)
        rows = version.lines.select_related('category', 'schedule_task', 'currency', 'cost_center').all()
        paginator = Pagination()
        page = paginator.paginate_queryset(rows, self.request)
        return paginator.get_paginated_response(BudgetLineSerializer(page, many=True).data)

    def detail(self, line_id):
        return BudgetLineSerializer(self._get(line_id)).data

    @transaction.atomic
    def create(self, payload):
        version = self._get_version(payload.get('version'), require_draft=True)
        serializer = BudgetLineWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        line = serializer.save()
        self._apply_amounts(line, fx_override=payload.get('fx_rate'))
        line.save()
        self._recompute_version(version)
        self._log('CREATE', line, additional_context={'event': 'budget_line_created'})
        return BudgetLineSerializer(line).data

    @transaction.atomic
    def update(self, line_id, payload):
        line = self._get(line_id)
        if line.version.status not in EDITABLE_VERSION_STATUSES:
            raise ValidationError("Lines can only be changed while the version is in draft.")
        previous = BudgetLineSerializer(line).data
        serializer = BudgetLineWriteSerializer(line, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        line = serializer.save()
        self._apply_amounts(line, fx_override=payload.get('fx_rate'))
        line.save()
        self._recompute_version(line.version)
        self._log('UPDATE', line, changes=self._changes(previous, BudgetLineSerializer(line).data))
        return BudgetLineSerializer(line).data

    @transaction.atomic
    def delete(self, line_id):
        line = self._get(line_id)
        if line.version.status not in EDITABLE_VERSION_STATUSES:
            raise ValidationError("Lines can only be changed while the version is in draft.")
        version = line.version
        self._log('DELETE', line)
        line.delete()
        self._recompute_version(version)
        return "Budget line deleted successfully."

    @transaction.atomic
    def bulk_upsert(self, payload):
        """Create/update many lines on a version in one call. payload: {version, lines:[...]}."""
        version = self._get_version(payload.get('version'), require_draft=True)
        rows = payload.get('lines')
        if not isinstance(rows, list) or not rows:
            raise ValidationError("lines must be a non-empty list.")
        results = []
        for row in rows:
            data = dict(row)
            data['version'] = str(version.pk)
            line_id = data.pop('id', None)
            if line_id:
                line = BudgetLine.objects.filter(pk=line_id, version=version).first()
                if not line:
                    raise ValidationError(f"Line {line_id} not found on this version.")
                serializer = BudgetLineWriteSerializer(line, data=data, partial=True)
            else:
                serializer = BudgetLineWriteSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            line = serializer.save()
            self._apply_amounts(line, fx_override=row.get('fx_rate'))
            line.save()
            results.append(line)
        self._recompute_version(version)
        self._log('UPDATE', version, operation="Budget lines bulk-upserted",
                  additional_context={'event': 'budget_lines_bulk_upsert', 'count': len(results)})
        return BudgetLineSerializer(results, many=True).data


# ===================== BudgetCategory =====================
class BudgetCategoryUtils(_BaseBudgetUtils):

    def utils(self):
        """
        MetadataBuilder contract: ``?static=true`` -> choices and ``companies``;
        ``?budget_categories=true`` / ``?accounts=true`` -> the company of ``?project=<code>``, paged.
        """
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('cost_nature', COST_NATURE_CHOICES)
            builder.add_value('center_type', {'cost': 'Cost', 'profit': 'Profit'})
            builder.add_companies(self.user_companies)
        if builder.wants('budget_categories') or builder.wants('accounts'):
            builder.required_param('project', 'Project')
            company_id = builder.require_project_company('project')
        if builder.wants('budget_categories'):
            builder.add_list('budget_categories', BudgetCategory.objects.filter(company__id=company_id).order_by('code'),
                             ['id', 'code', 'name'], ['code', 'name'])
        if builder.wants('accounts'):
            builder.add_posting_accounts('accounts')
        return builder.build()

    def _company(self, company_id):
        self._require_company(company_id)
        from snapshot.models import CompanyModelSnapShot
        company = CompanyModelSnapShot.objects.filter(id=company_id).first()
        if not company:
            raise ValidationError("Company not found.")
        return company

    def _get(self, category_id):
        obj = SystemManager.validate_user_access(
            BudgetCategory, category_id, self.user_companies, {"company__in": self.user_companies})
        if not obj:
            raise BudgetCategory.DoesNotExist(f"Budget category {category_id} not found.")
        return obj

    def fetch(self):
        project_code = self.request.query_params.get('project')
        company = Project.objects.get(project_code=project_code).project_type.company
        qs = BudgetCategory.objects.filter(company=company)
        if self.request.query_params.get('cost_nature'):
            qs = qs.filter(cost_nature=self.request.query_params['cost_nature'])
        qs = qs.order_by('code')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(BudgetCategorySerializer(page, many=True).data)

    @transaction.atomic
    def create(self, payload):
        company = self._company(payload.get('company') or payload.get('company_id'))
        data = dict(payload)
        serializer = BudgetCategorySerializer(data=data)
        serializer.is_valid(raise_exception=True)
        code = payload.get('code') or generate_unique_code(BudgetCategory, company, 'BCAT')
        instance = serializer.save(company=company, code=code)
        self._log('CREATE', instance)
        return BudgetCategorySerializer(instance).data

    @transaction.atomic
    def update(self, category_id, payload):
        obj = self._get(category_id)
        previous = BudgetCategorySerializer(obj).data
        serializer = BudgetCategorySerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, BudgetCategorySerializer(instance).data))
        return BudgetCategorySerializer(instance).data

    @transaction.atomic
    def delete(self, category_id):
        obj = self._get(category_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Budget category deleted successfully."

    @transaction.atomic
    def seed_defaults(self, payload):
        company = self._company(payload.get('company') or payload.get('company_id'))
        created = []
        for cost_nature, code, name in DEFAULT_CATEGORIES:
            obj, made = BudgetCategory.objects.get_or_create(
                company=company, code=code,
                defaults={'name': name, 'cost_nature': cost_nature})
            if made:
                created.append(obj)
                self._log('CREATE', obj, operation="Seeded default category")
        return {'created': len(created), 'categories': BudgetCategorySerializer(
            BudgetCategory.objects.filter(company=company).order_by('code'), many=True).data}


# ===================== Cost/Profit centers (read) =====================
class BudgetCenterUtils(_BaseBudgetUtils):
    """Read-only listing of cost/profit centers (creation lives in the cost_center module)."""

    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = CostCenter.objects.filter(company__id=company_id, is_active=True)
        kind = self.request.query_params.get('center_kind')
        if kind in ('cost', 'profit'):
            qs = qs.filter(center_kind=kind)
        qs = qs.order_by('cost_center_name')
        return [{
            'id': str(c.id), 'name': c.cost_center_name, 'short_name': c.short_name,
            'center_kind': c.center_kind, 'project': str(c.cost_center_project_id) if c.cost_center_project_id else None,
        } for c in qs]


# ===================== Cost loading, actuals & variance =====================
# resource_type → budget cost_type
_RESOURCE_COST_TYPE = {'personnel': 'labor', 'equipment': 'equipment', 'material': 'procurement'}
# Posted-journal states that count as actuals; open-PO states that count as commitments.
_POSTED_JOURNAL_STATES = ('POSTED',)
_OPEN_PO_STATES = ('APPROVED', 'SENT_TO_VENDOR', 'PARTIALLY_RECEIVED', 'PARTIALLY_BILLED')


class BudgetActualsUtils(_BaseBudgetUtils):
    """Cost loading (BOQ + resource assignments), finance-actual sync and variance."""

    def _get_version(self, version_id, *, require_draft=False):
        version = (BudgetVersion.objects.select_related('budget__company', 'budget__base_currency', 'budget__project')
                   .filter(pk=version_id, budget__company__in=self.user_companies).first())
        if not version:
            raise ValidationError("Budget version not found or not accessible.")
        if require_draft and version.status not in EDITABLE_VERSION_STATUSES:
            raise ValidationError(f"Lines can only be loaded while the version is in draft (status: {version.status}).")
        return version

    @staticmethod
    def build_boq_budget_line_data(boq_line):
        """Pure map of a BOQBudgetingLine → BudgetLine field dict (unit-testable with a stub)."""
        item = getattr(boq_line, 'boq_item', None)
        boq_item_type = getattr(boq_line, 'boq_item_type', None)
        cost_type = 'subcontract' if boq_item_type == 'service' else (
            'overhead' if boq_item_type == 'overhead' else 'procurement')
        return {
            'cost_type': cost_type,
            'cost_nature': 'capex' if cost_type == 'procurement' else 'opex',
            'description': getattr(item, 'name', None) or 'BOQ line',
            'quantity': getattr(boq_line, 'planned_quantity', Decimal('0')) or Decimal('0'),
            'unit_rate': getattr(boq_line, 'planned_rate', Decimal('0')) or Decimal('0'),
        }

    def _quantize(self, value):
        return Decimal(value or 0).quantize(Decimal('0.001'))

    def _recompute(self, version):
        lines = version.lines.all().values('planned_amount_base', 'tax_amount', 'cost_type', 'cost_nature')
        result = rollup_lines(lines, version.contingency_amount)
        version.total_planned_cost = result['total_planned_cost']
        version.save(update_fields=['total_planned_cost', 'updated_at'])
        return result

    # ---- load from BOQ estimate ----
    @transaction.atomic
    def load_from_boq(self, payload):
        version = self._get_version(payload.get('version'), require_draft=True)
        boq_version_id = payload.get('boq_version')
        if not boq_version_id:
            raise ValidationError("boq_version (a BOQ BudgetVersion id) is required.")
        from project_management.budgeting_and_estimation.models import BOQBudgetVersion, BOQBudgetingLine
        boq_version = BOQBudgetVersion.objects.filter(pk=boq_version_id).first()
        if not boq_version:
            raise ValidationError("BOQ budget version not found.")
        boq_lines = BOQBudgetingLine.objects.filter(version_id=boq_version).select_related('boq_item', 'unit')
        if not boq_lines.exists():
            raise ValidationError("The selected BOQ budget version has no lines.")

        base_currency = version.budget.base_currency
        version.lines.filter(source='boq').delete()
        created = []
        for idx, boq_line in enumerate(boq_lines, start=1):
            data = self.build_boq_budget_line_data(boq_line)
            line = BudgetLine(
                version=version, source='boq', boq_budget_line=boq_line,
                currency=base_currency, unit=getattr(boq_line, 'unit', None),
                sort_order=idx, fx_rate=Decimal('1'),
                cost_type=data['cost_type'], cost_nature=data['cost_nature'],
                description=data['description'], quantity=data['quantity'], unit_rate=data['unit_rate'],
            )
            amounts = compute_line_amounts(line.quantity, line.unit_rate, Decimal('1'))
            line.planned_amount = amounts['planned_amount']
            line.planned_amount_base = amounts['planned_amount_base']
            line.save()
            created.append(line)
        self._recompute(version)
        self._log('UPDATE', version, operation="Loaded lines from BOQ estimate",
                  additional_context={'event': 'budget_load_from_boq', 'count': len(created)})
        return BudgetLineSerializer(created, many=True).data

    # ---- load from resource assignments (cost loading) ----
    @transaction.atomic
    def load_resource_costs(self, payload):
        from ..models import ResourceAssignment
        version = self._get_version(payload.get('version'), require_draft=True)
        budget = version.budget
        schedule = budget.linked_schedule
        if payload.get('schedule'):
            from ..models import ProjectSchedule
            schedule = ProjectSchedule.objects.filter(pk=payload['schedule']).first()
        if not schedule:
            raise ValidationError("No schedule to load from: set the budget's linked_schedule or pass schedule.")

        assignments = (ResourceAssignment.objects
                       .filter(task__schedule=schedule)
                       .select_related('task', 'resource'))
        # Aggregate planned_cost by (task, cost_type).
        groups = {}
        for a in assignments:
            if not a.planned_cost:
                continue
            resource_type = getattr(a.resource, 'resource_type', None)
            cost_type = _RESOURCE_COST_TYPE.get(resource_type, 'other')
            key = (a.task_id, cost_type, a.task.task_name)
            groups[key] = groups.get(key, Decimal('0')) + Decimal(a.planned_cost)

        base_currency = budget.base_currency
        version.lines.filter(source='resource_load').delete()
        created = []
        for idx, ((task_id, cost_type, task_name), total) in enumerate(groups.items(), start=1):
            total = self._quantize(total)
            line = BudgetLine(
                version=version, source='resource_load', schedule_task_id=task_id,
                cost_type=cost_type, cost_nature='opex', currency=base_currency,
                description=f"{task_name} — {cost_type}", quantity=Decimal('1'),
                unit_rate=total, fx_rate=Decimal('1'),
                planned_amount=total, planned_amount_base=total, sort_order=idx,
            )
            line.save()
            created.append(line)
        self._recompute(version)
        self._log('UPDATE', version, operation="Loaded resource cost lines",
                  additional_context={'event': 'budget_load_resource_costs', 'count': len(created)})
        return BudgetLineSerializer(created, many=True).data

    # ---- finance actuals + variance ----
    def _open_commitment_base(self, budget):
        """
        Best-effort open-PO commitment attributable to the budget's project
        (PO → requisition → project). Defensive: any procurement-schema mismatch
        yields 0 rather than failing the whole sync — commitments are advisory.
        """
        try:
            from procurement.purchase_order.models import PurchaseOrderLineItems
            # PO line → PO → RequisitionRaisedForPO → Requisition → project.
            lines = (PurchaseOrderLineItems.objects
                     .filter(purchase_order__requisition__requisition_no__project=budget.project,
                             purchase_order__status__in=_OPEN_PO_STATES)
                     .only('ordered_quantity', 'received_quantity', 'unit_price'))
            total = Decimal('0')
            for l in lines:
                remaining = (l.ordered_quantity or Decimal('0')) - (l.received_quantity or Decimal('0'))
                if remaining and remaining > 0:
                    total += remaining * (l.unit_price or Decimal('0'))
            return self._quantize(total)
        except Exception as e:
            logger.warning(f"Open-commitment computation skipped (procurement schema): {e}")
            return Decimal('0')

    @transaction.atomic
    def sync_actuals(self, payload):
        """Pull posted GL actuals per line, compute commitments, materialise variance."""
        from accounting.models import JournalLine
        version_id = payload.get('version')
        budget_id = payload.get('budget')
        if version_id:
            version = self._get_version(version_id)
        elif budget_id:
            budget = ProjectBudget.objects.filter(pk=budget_id, company__in=self.user_companies).first()
            if not budget:
                raise ValidationError("Budget not found or not accessible.")
            version = (budget.versions.filter(is_baseline=True).first()
                       or budget.versions.filter(is_current=True).first())
            if not version:
                raise ValidationError("Budget has no baseline/current version to sync against.")
        else:
            raise ValidationError("version or budget is required.")

        budget = version.budget
        as_of = payload.get('as_of') or now().date()

        # Document content types whose spend is already booked as a dedicated
        # BudgetActualLink source (e.g. Material Issue → 'material_issue'). Their GL
        # journal lines must be excluded from the gl_journal pull so the same spend
        # is never counted twice in variance.
        from django.contrib.contenttypes.models import ContentType
        from inventory_management.material_issue.models import MaterialIssue
        _dedicated_source_cts = [ContentType.objects.get_for_model(MaterialIssue).pk]

        # 1) actuals from posted GL journal lines, matched per budget line (gl_account [+ cost_center]).
        actual_by_type = {}
        for line in version.lines.select_related('gl_account', 'cost_center').all():
            if not line.gl_account_id:
                continue
            jl_qs = JournalLine.objects.filter(
                entry__company=budget.company, account=line.gl_account, entry__status__in=_POSTED_JOURNAL_STATES,
            ).exclude(entry__external_model_content_type_id__in=_dedicated_source_cts)
            if line.cost_center_id:
                jl_qs = jl_qs.filter(cost_center=line.cost_center)
            for jl in jl_qs.select_related('entry'):
                amount = self._quantize((jl.debit or Decimal('0')) - (jl.credit or Decimal('0')))
                BudgetActualLink.objects.update_or_create(
                    budget_line=line, actual_source='gl_journal', actual_reference_id=str(jl.pk),
                    defaults={'actual_amount_base': amount, 'actual_date': jl.entry.date,
                              'description': jl.description or ''},
                )
            line_actual = line.actual_links.aggregate(s=Sum('actual_amount_base'))['s'] or Decimal('0')
            actual_by_type[line.cost_type] = actual_by_type.get(line.cost_type, Decimal('0')) + line_actual

        # 2) planned by cost_type (base + non-recoverable tax).
        planned_by_type = {}
        for line in version.lines.all():
            amt = Decimal(line.planned_amount_base or 0) + Decimal(line.tax_amount or 0)
            planned_by_type[line.cost_type] = planned_by_type.get(line.cost_type, Decimal('0')) + amt

        # 3) committed (open POs for the project) lands on the TOTAL row.
        committed_total = self._open_commitment_base(budget)

        # 4) materialise variance rows for this as_of date (replace).
        version.variances.filter(as_of_date=as_of).delete()
        rows = compute_variance_rows(planned_by_type, actual_by_type, committed_total)
        created = []
        for row in rows:
            created.append(BudgetVariance.objects.create(
                version=version, as_of_date=as_of, cost_type=row['cost_type'],
                planned_base=row['planned_base'], committed_base=row['committed_base'],
                actual_base=row['actual_base'], variance_base=row['variance_base'],
                variance_pct=row['variance_pct'],
            ))
        self._log('UPDATE', version, operation="Actuals synced & variance computed",
                  additional_context={'event': 'actuals_synced', 'as_of': str(as_of)})
        return {
            'version_id': str(version.pk), 'as_of': str(as_of),
            'committed_base': str(committed_total),
            'variance': BudgetVarianceSerializer(created, many=True).data,
        }

    def variance(self, version_id):
        version = self._get_version(version_id)
        as_of = self.request.query_params.get('as_of')
        qs = version.variances.all()
        if as_of:
            qs = qs.filter(as_of_date=as_of)
        else:
            latest = qs.order_by('-as_of_date').values_list('as_of_date', flat=True).first()
            qs = qs.filter(as_of_date=latest) if latest else qs.none()
        return BudgetVarianceSerializer(qs.order_by('cost_type'), many=True).data

    def fetch_actual_links(self, line_id):
        line = (BudgetLine.objects.filter(pk=line_id, version__budget__company__in=self.user_companies).first())
        if not line:
            raise ValidationError("Budget line not found or not accessible.")
        return BudgetActualLinkSerializer(line.actual_links.all(), many=True).data


# ===================== Cashflow planning =====================
class CashflowUtils(_BaseBudgetUtils):

    def utils(self):
        """
        MetadataBuilder contract: ``?static=true`` -> ``periods`` and ``companies``;
        ``?budgets=true`` (``company_id``) and ``?versions=true`` (``budget``) -> paged blocks.
        """
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_value('periods', ['week', 'month', 'quarter'])
            builder.add_companies(self.user_companies)
        if builder.wants('budgets'):
            builder.add_list('budgets',
                             ProjectBudget.objects.filter(company__id=builder.require_company()).order_by('code'),
                             ['id', 'code', 'title'], ['code', 'title'])
        if builder.wants('versions'):
            builder.add_list('versions',
                             BudgetVersion.objects.filter(budget__id=builder.required_param('budget', 'Budget'))
                             .order_by('-version_no'),
                             ['id', 'version_no', 'status'])
        return builder.build()

    def _get_budget(self, budget_id):
        budget = (ProjectBudget.objects.select_related('linked_schedule', 'base_currency')
                  .filter(pk=budget_id, company__in=self.user_companies).first())
        if not budget:
            raise ValidationError("Budget not found or not accessible.")
        return budget

    def _resolve_version(self, budget, version_id):
        if version_id:
            v = budget.versions.filter(pk=version_id).first()
            if not v:
                raise ValidationError("Version not found on this budget.")
            return v
        return (budget.versions.filter(is_baseline=True).first()
                or budget.versions.filter(is_current=True).first()
                or budget.versions.order_by('-version_no').first())

    def fetch(self):
        budget_id = self.request.query_params.get('budget')
        if not budget_id:
            raise ValidationError("budget is required")
        budget = self._get_budget(budget_id)
        plans = budget.cashflow_plans.all().order_by('-created_at')
        return CashflowPlanSerializer(plans, many=True).data

    @transaction.atomic
    def generate(self, payload):
        budget = self._get_budget(payload.get('budget'))
        version = self._resolve_version(budget, payload.get('version'))
        if not version:
            raise ValidationError("Budget has no version to phase.")
        schedule = budget.linked_schedule
        period = payload.get('period', 'month')
        if period not in ('week', 'month', 'quarter'):
            raise ValidationError("period must be week, month or quarter.")

        default_date = schedule.planning_start_date if schedule else (budget.created_at.date())
        # Build cost items: time-phase by the linked task's dates, else at the plan start.
        items = []
        for line in version.lines.select_related('schedule_task').all():
            amount = Decimal(line.planned_amount_base or 0) + Decimal(line.tax_amount or 0)
            if not amount:
                continue
            task = line.schedule_task
            start = task.planned_start if task else default_date
            end = task.planned_end if task else default_date
            items.append({'amount': amount, 'start': start, 'end': end, 'cost_type': line.cost_type})

        outflows = time_phase_costs(items, period)
        # Inflows: explicit payload schedule [{date, amount}] + payment-milestone markers.
        inflow_by_bucket = {}
        for row in payload.get('inflows', []) or []:
            try:
                d = row['date']; amt = Decimal(str(row.get('amount', 0)))
            except (KeyError, TypeError, ValueError):
                raise ValidationError("Each inflow needs a date and amount.")
            from ..engine_core.budget.cashflow import bucket_key
            from datetime import date as _date
            if isinstance(d, str):
                d = _date.fromisoformat(d)
            inflow_by_bucket[bucket_key(d, period)] = inflow_by_bucket.get(bucket_key(d, period), Decimal('0')) + amt

        # Union of bucket dates, ordered.
        all_dates = sorted(set([o['bucket_date'] for o in outflows]) | set(inflow_by_bucket))
        outflow_map = {o['bucket_date']: o['outflow'] for o in outflows}

        start_date = all_dates[0] if all_dates else default_date
        end_date = all_dates[-1] if all_dates else default_date

        # Replace prior plans for this budget+period.
        budget.cashflow_plans.filter(version=version, period=period).delete()
        plan = CashflowPlan.objects.create(
            budget=budget, version=version, period=period,
            start_date=start_date, end_date=end_date, currency=budget.base_currency)

        cumulative = Decimal('0')
        for d in all_dates:
            inflow = inflow_by_bucket.get(d, Decimal('0'))
            outflow = outflow_map.get(d, Decimal('0'))
            net = inflow - outflow
            cumulative += net
            CashflowBucket.objects.create(
                plan=plan, bucket_date=d, inflow_amount=inflow, outflow_amount=outflow,
                net_amount=net, cumulative_amount=cumulative,
                source='milestone' if (inflow and not outflow) else 'plan')

        if payload.get('push'):
            self._push_to_cash_forecasting(budget, plan)

        self._log('CREATE', plan, operation="Cashflow plan generated",
                  additional_context={'event': 'cashflow_generated', 'period': period, 'buckets': len(all_dates)})
        return CashflowPlanSerializer(plan).data

    def _push_to_cash_forecasting(self, budget, plan):
        """Push planned outflows to accounting.cash_forecasting (source=PROJECT). Defensive."""
        try:
            from accounting.cash_forecasting.models import CashForecast, CashForecastLine
            horizon = {'week': 'WEEKLY', 'month': 'MONTHLY', 'quarter': 'QUARTERLY'}.get(plan.period, 'MONTHLY')
            forecast = CashForecast.objects.create(
                company=budget.company, horizon=horizon, as_of=now().date(), opening_balance=Decimal('0'))
            for bucket in plan.buckets.all():
                CashForecastLine.objects.create(
                    forecast=forecast, bucket_date=bucket.bucket_date, source='PROJECT',
                    inflow=bucket.inflow_amount, outflow=bucket.outflow_amount,
                    note=f"Budget {budget.title} cashflow")
            plan.pushed_to_forecast = True
            plan.save(update_fields=['pushed_to_forecast', 'updated_at'])
        except Exception as e:
            logger.warning(f"Cash-forecasting push skipped: {e}")


# ===================== Rolling forecast =====================
class RollingForecastUtils(_BaseBudgetUtils):

    def _get_budget(self, budget_id):
        budget = ProjectBudget.objects.filter(pk=budget_id, company__in=self.user_companies).first()
        if not budget:
            raise ValidationError("Budget not found or not accessible.")
        return budget
    
    def utils(self):
        """MetadataBuilder contract: ``?static=true`` -> ``methods`` and ``companies``; ``?budgets=true`` (``company_id``)."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_value('methods', {
                'percent_complete': 'Percent Complete',
                'units_complete': 'Units Complete',
                'cost_to_finish': 'Cost to Finish',
                'evm_cpi': 'EVM CPI',
                'evm_manual': 'EVM Manual',
            })
            builder.add_companies(self.user_companies)
        if builder.wants('budgets'):
            builder.add_list('budgets',
                             ProjectBudget.objects.filter(company__id=builder.require_company()).order_by('code'),
                             ['id', 'code', 'title'], ['code', 'title'])
        return builder.build()

    def fetch(self):
        budget_id = self.request.query_params.get('budget')
        if not budget_id:
            raise ValidationError("budget is required")
        budget = self._get_budget(budget_id)
        return RollingForecastSerializer(budget.rolling_forecasts.all(), many=True).data

    @transaction.atomic
    def recompute(self, payload):
        budget = self._get_budget(payload.get('budget'))
        version = (budget.versions.filter(is_baseline=True).first()
                   or budget.versions.filter(is_current=True).first())
        if not version:
            raise ValidationError("Budget has no baseline/current version to forecast.")

        bac = Decimal(version.total_planned_cost or 0)
        # Actuals to date = sum of this version's actual links.
        actual = (BudgetActualLink.objects.filter(budget_line__version=version)
                  .aggregate(s=Sum('actual_amount_base'))['s'] or Decimal('0'))
        method = payload.get('method', 'evm_cpi')
        as_of = payload.get('as_of') or now().date()

        if method in WIP_METHODS:
            # WIP revised-estimate methods (G1): EAC from estimated %, units, or cost-to-finish.
            try:
                result = revised_estimate(
                    method, actual=actual,
                    estimated_percent_complete=payload.get('estimated_percent_complete'),
                    units_completed=payload.get('units_completed'),
                    units_budgeted=payload.get('units_budgeted'),
                    estimate_to_finish=payload.get('estimate_to_finish'),
                )
            except ValueError as exc:
                raise ValidationError(str(exc))
            forecast = RollingForecast.objects.create(
                budget=budget, version=version, as_of_date=as_of, bac_base=bac, actual_base=actual,
                cpi=Decimal('1'), etc_base=result['etc_base'], eac_base=result['eac_base'],
                method=method, confidence=payload.get('confidence'),
                percent_complete=result['percent_complete'],
                estimated_percent_complete=payload.get('estimated_percent_complete') or None,
                units_completed=payload.get('units_completed') or None,
                units_budgeted=payload.get('units_budgeted') or None,
                estimate_to_finish=payload.get('estimate_to_finish') or None,
            )
        else:
            try:
                cpi = Decimal(str(payload.get('cpi', '1'))) or Decimal('1')
            except (TypeError, ValueError):
                cpi = Decimal('1')
            etc_manual = payload.get('etc_manual')
            result = rolling_forecast(bac, actual, cpi, method=method, etc_manual=etc_manual)
            forecast = RollingForecast.objects.create(
                budget=budget, version=version, as_of_date=as_of, bac_base=bac, actual_base=actual,
                cpi=result['cpi'], etc_base=result['etc_base'], eac_base=result['eac_base'],
                method=method, confidence=payload.get('confidence'))
        self._log('CREATE', forecast, operation="Rolling forecast recomputed",
                  additional_context={'event': 'rolling_forecast', 'method': method})
        return RollingForecastSerializer(forecast).data