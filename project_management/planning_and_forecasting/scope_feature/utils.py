from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils.timezone import now
from django.utils.text import capfirst

from audit.mixins import AuditLogMixin
from snapshot.models import CompanyModelSnapShot
from sync_consumer.utils import HRMServiceClient
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.signatory_layer.models import (
    ERPSignatoryEngine, ERPSignatoryApproval, NOTIFICATION_APPROVAL_LINK_DICT,
)

from project_management.models import Project
from ..models import ScopeBaseline, Deliverable, ScopeItem, ScopeChangeRequest, ScopeChangeLine
from ..common import build_object_history
from ..serializers.scope_serializer import (
    ScopeBaselineListSerializer, ScopeBaselineDetailSerializer, ScopeBaselineCreateSerializer,
    ScopeBaselineUpdateSerializer, DeliverableSerializer, ScopeItemSerializer,
    ScopeChangeRequestListSerializer, ScopeChangeRequestDetailSerializer,
    ScopeChangeRequestCreateSerializer, ScopeChangeRequestUpdateSerializer, ScopeChangeLineSerializer,
)
from snapshot.serializers import CompanyModelSnapshotListSerializer

import logging
from ..common import assert_project_in_scope, user_locations_for
logger = logging.getLogger(__name__)

EDITABLE_BASELINE_STATUSES = {'draft'}


class ScopeUtils:
    """Business logic for scope baselines, deliverables, scope items and change requests."""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company, self.user_companies = self.user_access_service_utils.get_user_company()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    def utils(self):
        """
        MetadataBuilder contract: ``?static=true`` -> choices and ``companies``;
        ``?parent_scope_items=true&project=<code>`` -> that project's scope items, paged.
        """
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('deliverables', Deliverable.DELIVERABLE_TYPE_CHOICES)
            builder.add_choices('baseline_status', ScopeBaseline.STATUS_CHOICES)
            builder.add_choices('change_request_status', ScopeChangeRequest.STATUS_CHOICES)
            # Two different things used to share the `scope_items` key: the
            # inclusion CHOICES, then -- whenever `?project=` was supplied --
            # a list of existing item records that silently replaced them. The
            # Inclusion dropdown consequently rendered "[object Object]".
            builder.add_choices('scope_items', ScopeItem.INCLUSION_CHOICES)
            builder.add_choices('scope_item_inclusions', ScopeItem.INCLUSION_CHOICES)
            builder.add_choices('scope_change_requests', ScopeChangeRequest.CHANGE_TYPE_CHOICES)
            builder.add_choices('scope_change_line_actions', ScopeChangeLine.ACTION_CHOICES)
            builder.add_value('companies', CompanyModelSnapshotListSerializer(self.user_company).data)
        if builder.wants('parent_scope_items'):
            project_code = builder.required_param('project', 'Project')
            project = (Project.objects.select_related('project_type__company')
                       .filter(project_code=project_code).first())
            if project is None:
                raise ValidationError("Project not found.")
            # Scoped to THIS project and to the caller, not to the whole
            # company: asking for one project's parents returned every
            # other project's scope items, across locations the caller
            # may not hold.
            self._check_project_access(project)
            builder.add_list('parent_scope_items',
                             ScopeItem.objects.filter(scope_baseline__project=project).order_by('code'),
                             ['id', 'code', 'name'], ['code', 'name'])
        return builder.build()

    # ---------------- helpers ----------------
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

    def _get_baseline(self, baseline_id):
        baseline = (ScopeBaseline.objects
                    .select_related('project__project_type__company')
                    .filter(pk=baseline_id).first())
        if not baseline:
            raise ScopeBaseline.DoesNotExist(f"Scope baseline {baseline_id} not found.")
        self._check_project_access(baseline.project)
        return baseline

    def _log(self, action, instance, **kwargs):
        self.audit_logger.log_action(request=self.request, action=action, instance=instance, **kwargs)

    def _changes(self, old, new):
        return self.audit_logger._get_changes(old_data=old, new_data=new)

    # ---------------- baseline CRUD ----------------
    def fetch_baselines(self):
        project_code = self.request.query_params.get('project')
        if not project_code:
            raise ValidationError("project (project_code) is required")
        try:
            project = Project.objects.select_related('project_type__company').get(project_code=project_code)
        except Project.DoesNotExist:
            raise ValidationError(f"Project {project_code} not found.")
        self._check_project_access(project)

        qs = ScopeBaseline.objects.filter(project=project)
        status = self.request.query_params.get('status')
        if status and status != 'All':
            qs = qs.filter(status=status)
        qs = qs.order_by('-version_no')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(ScopeBaselineListSerializer(page, many=True).data)

    def get_baseline_detail(self, baseline_id):
        return ScopeBaselineDetailSerializer(self._get_baseline(baseline_id),context={'request':self.request}).data

    @transaction.atomic
    def create_baseline(self, payload):
        project_code = payload.get('project')
        try:
            project = Project.objects.select_related('project_type__company').get(project_code=project_code)
        except Project.DoesNotExist:
            raise ValidationError(f"Project {project_code} not found.")
        self._check_project_access(project)

        next_version = (ScopeBaseline.objects.filter(project=project)
                        .aggregate(m=Max('version_no'))['m'] or 0) + 1
        data = dict(payload)
        data['project'] = project.pk
        serializer = ScopeBaselineCreateSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(version_no=next_version)
        self._log('CREATE', instance, additional_context={'event': 'scope_baseline_created', 'version_no': next_version})
        return ScopeBaselineDetailSerializer(instance, context={'request': self.request}).data

    @transaction.atomic
    def update_baseline(self, baseline_id, payload):
        baseline = self._get_baseline(baseline_id)
        if baseline.status not in EDITABLE_BASELINE_STATUSES:
            raise ValidationError(f"Scope baseline can only be edited in draft (current status: {baseline.status}).")
        previous = ScopeBaselineDetailSerializer(baseline, context={'request': self.request}).data
        serializer = ScopeBaselineUpdateSerializer(baseline, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, ScopeBaselineDetailSerializer(instance, context={'request': self.request}).data))
        return ScopeBaselineDetailSerializer(instance, context={'request': self.request}).data

    @transaction.atomic
    def delete_baseline(self, baseline_id):
        baseline = self._get_baseline(baseline_id)
        if baseline.status not in EDITABLE_BASELINE_STATUSES:
            raise ValidationError("Only draft scope baselines can be deleted.")
        self._log('DELETE', baseline)
        baseline.delete()
        return "Scope baseline deleted successfully."

    @transaction.atomic
    def submit_baseline(self, baseline_id):
        baseline = self._get_baseline(baseline_id)
        if baseline.status != 'draft':
            raise ValidationError(f"Only draft baselines can be submitted (current status: {baseline.status}).")
        if not baseline.scope_items.exists() and not baseline.deliverables.exists():
            raise ValidationError("Add at least one deliverable or scope item before submitting.")

        company = self._project_company(baseline.project)
        content_type = SystemManager._get_content_type("ScopeBaseline")
        try:
            engine = ERPSignatoryEngine.objects.get(company=company, task_content_type=content_type)
        except ERPSignatoryEngine.DoesNotExist:
            raise ValidationError("No signatory engine is configured for Scope Baseline approvals for this company.")

        baseline.status = 'submitted'
        baseline.save(update_fields=['status', 'updated_at'])

        has_previous_approvals = ERPSignatoryApproval.all_objects.filter(
            task_content_type=content_type, task_object_id=str(baseline.pk),
        ).exists()
        if has_previous_approvals:
            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            title = f'Scope Baseline Approval Required: {baseline.title} (v{baseline.version_no})'
            description = f'Scope Baseline "{baseline.title}" (v{baseline.version_no}) requires approval.'
            ERPSignatoryApproval.reset_all_approvals(baseline)
            ERPSignatoryApproval.notify_current_layer(baseline, title, description, model_name)
        else:
            ERPSignatoryApproval.create_approvals_for_task(baseline, engine, {})

        self._log('UPDATE', baseline, operation="Submitted for approval",
                  additional_context={'event': 'scope_baseline_submitted'})
        return {
            'scope_baseline_id': str(baseline.pk), 'status': baseline.status,
            'approval_status': ERPSignatoryApproval.get_task_status(baseline),
        }

    @transaction.atomic
    def freeze_baseline(self, baseline_id):
        baseline = self._get_baseline(baseline_id)
        if baseline.status != 'approved':
            raise ValidationError(f"Only approved baselines can be frozen (current status: {baseline.status}).")
        baseline.status = 'frozen'
        baseline.frozen_at = now()
        baseline.save(update_fields=['status', 'frozen_at', 'updated_at'])
        self._log('UPDATE', baseline, operation="Scope frozen",
                  additional_context={'event': 'scope_freeze'})
        return ScopeBaselineDetailSerializer(baseline, context={'request': self.request}).data

    @transaction.atomic
    def set_current(self, baseline_id):
        baseline = self._get_baseline(baseline_id)
        if baseline.status not in {'approved', 'frozen'}:
            raise ValidationError("Only approved or frozen baselines can be made current.")
        ScopeBaseline.objects.filter(project=baseline.project, is_current=True).exclude(pk=baseline.pk).update(
            is_current=False, status='superseded'
        )
        baseline.is_current = True
        baseline.save(update_fields=['is_current', 'updated_at'])
        self._log('UPDATE', baseline, operation="Set as current scope baseline",
                  additional_context={'event': 'scope_set_current'})
        return ScopeBaselineDetailSerializer(baseline, context={'request': self.request}).data

    def get_baseline_history(self, baseline_id):
        baseline = self._get_baseline(baseline_id)
        return build_object_history(baseline, {
            'scope_baseline_id': str(baseline.pk), 'version_no': baseline.version_no,
            'title': baseline.title, 'status': baseline.status,
        })

    # ---------------- deliverables ----------------
    def _editable_baseline_or_raise(self, baseline):
        if baseline.status not in EDITABLE_BASELINE_STATUSES:
            raise ValidationError(f"Scope baseline is {baseline.status}; its items cannot be edited. Use a change request.")

    @transaction.atomic
    def create_deliverable(self, payload):
        baseline = self._get_baseline(payload.get('scope_baseline'))
        self._editable_baseline_or_raise(baseline)
        data = dict(payload)
        if not data.get('code'):
            # `unique_together (scope_baseline, code)` makes DRF's UniqueTogetherValidator
            # force `code` present regardless of extra_kwargs, so mint it up front —
            # reusing the model's own scheme rather than inventing a second one.
            data['code'] = Deliverable(
                scope_baseline=baseline, project=baseline.project,
                deliverable_type=data.get('deliverable_type') or 'product',
            )._generate_code()
        serializer = DeliverableSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(project=baseline.project)
        self._log('CREATE', instance)
        return DeliverableSerializer(instance).data

    @transaction.atomic
    def update_deliverable(self, deliverable_id, payload):
        try:
            deliverable = Deliverable.objects.select_related('scope_baseline__project__project_type__company').get(pk=deliverable_id)
        except Deliverable.DoesNotExist:
            raise Deliverable.DoesNotExist(f"Deliverable {deliverable_id} not found.")
        self._check_project_access(deliverable.project)
        self._editable_baseline_or_raise(deliverable.scope_baseline)
        # Phase-7 quality gate: a deliverable cannot be accepted while it has unmet
        # mandatory acceptance criteria (no criteria ⇒ allowed).
        if payload.get('status') == 'accepted' and deliverable.status != 'accepted':
            from ..quality_feature.acceptance_guard import assert_acceptance_allowed
            assert_acceptance_allowed(deliverable, label="deliverable")
        previous = DeliverableSerializer(deliverable).data
        serializer = DeliverableSerializer(deliverable, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, DeliverableSerializer(instance).data))
        return DeliverableSerializer(instance).data

    @transaction.atomic
    def delete_deliverable(self, deliverable_id):
        try:
            deliverable = Deliverable.objects.select_related('scope_baseline__project__project_type__company').get(pk=deliverable_id)
        except Deliverable.DoesNotExist:
            raise Deliverable.DoesNotExist(f"Deliverable {deliverable_id} not found.")
        self._check_project_access(deliverable.project)
        self._editable_baseline_or_raise(deliverable.scope_baseline)
        self._log('DELETE', deliverable)
        deliverable.delete()
        return "Deliverable deleted successfully."

    # ---------------- scope items ----------------
    @transaction.atomic
    def create_scope_item(self, payload):
        baseline = self._get_baseline(payload.get('scope_baseline'))
        self._editable_baseline_or_raise(baseline)
        data = dict(payload)
        if not data.get('code'):
            seq = baseline.scope_items.count() + 1
            data['code'] = f"SI-{str(seq).zfill(3)}"
        serializer = ScopeItemSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('CREATE', instance)
        return ScopeItemSerializer(instance).data

    @transaction.atomic
    def update_scope_item(self, item_id, payload):
        try:
            item = ScopeItem.objects.select_related('scope_baseline__project__project_type__company').get(pk=item_id)
        except ScopeItem.DoesNotExist:
            raise ScopeItem.DoesNotExist(f"Scope item {item_id} not found.")
        self._check_project_access(item.scope_baseline.project)
        self._editable_baseline_or_raise(item.scope_baseline)
        previous = ScopeItemSerializer(item).data
        serializer = ScopeItemSerializer(item, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, ScopeItemSerializer(instance).data))
        return ScopeItemSerializer(instance).data

    @transaction.atomic
    def delete_scope_item(self, item_id):
        try:
            item = ScopeItem.objects.select_related('scope_baseline__project__project_type__company').get(pk=item_id)
        except ScopeItem.DoesNotExist:
            raise ScopeItem.DoesNotExist(f"Scope item {item_id} not found.")
        self._check_project_access(item.scope_baseline.project)
        self._editable_baseline_or_raise(item.scope_baseline)
        self._log('DELETE', item)
        item.delete()
        return "Scope item deleted successfully."

    # ---------------- change requests ----------------
    def _get_cr(self, cr_id):
        cr = (ScopeChangeRequest.objects
              .select_related('project__project_type__company', 'scope_baseline')
              .filter(pk=cr_id).first())
        if not cr:
            raise ScopeChangeRequest.DoesNotExist(f"Scope change request {cr_id} not found.")
        self._check_project_access(cr.project)
        return cr

    def fetch_change_requests(self):
        project_code = self.request.query_params.get('project')
        if not project_code:
            raise ValidationError("Project (project_code) is required")
        try:
            project = Project.objects.select_related('project_type__company').get(project_code=project_code)
        except Project.DoesNotExist:
            raise ValidationError(f"Project {project_code} not found.")
        self._check_project_access(project)
        qs = ScopeChangeRequest.objects.filter(project=project)
        status = self.request.query_params.get('status')
        if status and status != 'All':
            qs = qs.filter(status=status)
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(ScopeChangeRequestListSerializer(page, many=True).data)

    def get_cr_detail(self, cr_id):
        return ScopeChangeRequestDetailSerializer(self._get_cr(cr_id)).data

    @transaction.atomic
    def create_change_request(self, payload):
        baseline = self._get_baseline(payload.get('scope_baseline'))
        data = dict(payload)
        data['project'] = baseline.project.pk
        seq = ScopeChangeRequest.objects.filter(project=baseline.project).count() + 1
        data['cr_number'] = f"CR-{baseline.project.project_code}-{str(seq).zfill(3)}"
        serializer = ScopeChangeRequestCreateSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(cr_number=data['cr_number'])
        self._log('CREATE', instance)
        return ScopeChangeRequestDetailSerializer(instance).data

    @transaction.atomic
    def update_change_request(self, cr_id, payload):
        cr = self._get_cr(cr_id)
        if cr.status != 'draft':
            raise ValidationError(f"Only draft change requests can be edited (current status: {cr.status}).")
        previous = ScopeChangeRequestDetailSerializer(cr).data
        serializer = ScopeChangeRequestUpdateSerializer(cr, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, ScopeChangeRequestDetailSerializer(instance).data))
        return ScopeChangeRequestDetailSerializer(instance).data

    @transaction.atomic
    def add_change_line(self, cr_id, payload):
        cr = self._get_cr(cr_id)
        if cr.status != 'draft':
            raise ValidationError("Change lines can only be added while the CR is in draft.")
        data = dict(payload)
        data['change_request'] = cr.pk
        serializer = ScopeChangeLineSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', cr, operation=f"Change line added ({instance.action})",
                  additional_context={'event': 'cr_line_added'})
        return ScopeChangeLineSerializer(instance).data

    @transaction.atomic
    def submit_change_request(self, cr_id):
        cr = self._get_cr(cr_id)
        if cr.status != 'draft':
            raise ValidationError(f"Only draft change requests can be submitted (current status: {cr.status}).")
        if not cr.lines.exists():
            raise ValidationError("Add at least one change line before submitting.")

        company = self._project_company(cr.project)
        content_type = SystemManager._get_content_type("ScopeChangeRequest")
        try:
            engine = ERPSignatoryEngine.objects.get(company=company, task_content_type=content_type)
        except ERPSignatoryEngine.DoesNotExist:
            raise ValidationError("No signatory engine is configured for Scope Change Request approvals for this company.")

        cr.status = 'submitted'
        cr.save(update_fields=['status', 'updated_at'])

        has_previous_approvals = ERPSignatoryApproval.all_objects.filter(
            task_content_type=content_type, task_object_id=str(cr.pk),
        ).exists()
        if has_previous_approvals:
            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            title = f'Scope Change Request Approval Required: {cr.cr_number}'
            description = f'Scope Change Request {cr.cr_number} requires approval.'
            ERPSignatoryApproval.reset_all_approvals(cr)
            ERPSignatoryApproval.notify_current_layer(cr, title, description, model_name)
        else:
            ERPSignatoryApproval.create_approvals_for_task(cr, engine, {})

        self._log('UPDATE', cr, operation="CR submitted for approval",
                  additional_context={'event': 'cr_submitted'})
        return {
            'change_request_id': str(cr.pk), 'status': cr.status,
            'approval_status': ERPSignatoryApproval.get_task_status(cr),
        }

    def get_cr_history(self, cr_id):
        cr = self._get_cr(cr_id)
        return build_object_history(cr, {
            'change_request_id': str(cr.pk), 'cr_number': cr.cr_number, 'status': cr.status,
        })

    # ================= signatory post-resolution hooks (system-triggered) =================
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
        link = path_template.format(project_code=instance.project.project_code, id=instance.pk)
        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': notified_by.employee_id,
            'company_id': notified_by.company_reference_id,
            'link': link,
            'title': title,
            'description': description,
        })

    @staticmethod
    @transaction.atomic
    def post_baseline_approval(baseline_id):
        baseline = ScopeBaseline.objects.select_related('created_by').filter(pk=baseline_id).first()
        if not baseline:
            return
        baseline.status = 'approved'
        baseline.approved_at = now()
        baseline.save(update_fields=['status', 'approved_at', 'updated_at'])
        ScopeUtils._notify_requester(
            baseline, baseline.created_by, 'Scope Baseline',
            title=f'Scope Baseline Approved: {baseline.title} (v{baseline.version_no})',
            description=f'Scope Baseline "{baseline.title}" (v{baseline.version_no}) has been approved.',
        )

    @staticmethod
    @transaction.atomic
    def post_baseline_rejection(baseline_id):
        baseline = ScopeBaseline.objects.select_related('created_by').filter(pk=baseline_id).first()
        if not baseline:
            return
        baseline.status = 'rejected'
        baseline.save(update_fields=['status', 'updated_at'])
        ScopeUtils._notify_requester(
            baseline, baseline.created_by, 'Scope Baseline',
            title=f'Scope Baseline Rejected: {baseline.title} (v{baseline.version_no})',
            description=f'Scope Baseline "{baseline.title}" (v{baseline.version_no}) has been rejected. '
                        f'Please review and resubmit.',
        )

    @staticmethod
    @transaction.atomic
    def post_cr_approval(cr_id):
        """
        On CR approval: materialise a NEW scope baseline revision from the CR's
        source baseline, apply the CR's lines, make the new version current,
        supersede the old one, and mark the CR implemented.
        """
        cr = ScopeChangeRequest.objects.select_related('scope_baseline__project', 'requested_by').filter(pk=cr_id).first()
        if not cr:
            return
        source = cr.scope_baseline
        project = source.project

        next_version = (ScopeBaseline.objects.filter(project=project)
                        .aggregate(m=Max('version_no'))['m'] or 0) + 1
        new_baseline = ScopeBaseline.objects.create(
            project=project, version_no=next_version,
            title=f"{source.title} (rev via {cr.cr_number})",
            status='approved', parent_version=source, approved_at=now(),
            created_by=cr.requested_by,
        )

        # Deep-copy deliverables (old id -> new instance).
        deliverable_map = {}
        for deliverable in source.deliverables.all():
            clone = Deliverable.objects.create(
                scope_baseline=new_baseline, project=project, name=deliverable.name,
                code=deliverable.code, description=deliverable.description,
                acceptance_criteria=deliverable.acceptance_criteria, deliverable_type=deliverable.deliverable_type,
                due_date=deliverable.due_date, owner=deliverable.owner, status=deliverable.status,
                sort_order=deliverable.sort_order, created_by=deliverable.created_by,
            )
            deliverable_map[deliverable.pk] = clone

        # Deep-copy scope items (old id -> new instance), preserving deliverable links.
        item_map = {}
        source_items = list(source.scope_items.all())
        for item in source_items:
            clone = ScopeItem.objects.create(
                scope_baseline=new_baseline,
                deliverable=deliverable_map.get(item.deliverable_id) if item.deliverable_id else None,
                code=item.code, name=item.name, description=item.description, inclusion=item.inclusion,
                project_work=item.project_work, estimated_effort_hours=item.estimated_effort_hours,
                sort_order=item.sort_order,
            )
            item_map[item.pk] = clone
        # Re-link parent_item references within the new baseline.
        for item in source_items:
            if item.parent_item_id and item.pk in item_map and item.parent_item_id in item_map:
                clone = item_map[item.pk]
                clone.parent_item = item_map[item.parent_item_id]
                clone.save(update_fields=['parent_item'])

        # Apply CR lines against the new baseline.
        for line in cr.lines.all():
            payload = line.proposed_payload or {}
            if line.action == 'add':
                ScopeItem.objects.create(
                    scope_baseline=new_baseline,
                    code=payload.get('code') or f"SI-{new_baseline.scope_items.count() + 1:03d}",
                    name=payload.get('name', 'New scope item'),
                    description=payload.get('description'),
                    inclusion=payload.get('inclusion', 'in_scope'),
                    estimated_effort_hours=payload.get('estimated_effort_hours'),
                    sort_order=payload.get('sort_order', 0),
                )
            elif line.action == 'remove' and line.target_scope_item_id:
                clone = item_map.get(line.target_scope_item_id)
                if clone:
                    clone.delete()
            elif line.action == 'modify' and line.target_scope_item_id:
                clone = item_map.get(line.target_scope_item_id)
                if clone:
                    for field in ('name', 'description', 'inclusion', 'estimated_effort_hours', 'sort_order'):
                        if field in payload:
                            setattr(clone, field, payload[field])
                    clone.save()
            line.applied = True
            line.save(update_fields=['applied'])

        # Supersede old current, make new current.
        ScopeBaseline.objects.filter(project=project, is_current=True).exclude(pk=new_baseline.pk).update(
            is_current=False, status='superseded'
        )
        if source.status not in ('superseded',):
            source.is_current = False
            source.status = 'superseded'
            source.save(update_fields=['is_current', 'status', 'updated_at'])
        new_baseline.is_current = True
        new_baseline.save(update_fields=['is_current', 'updated_at'])

        cr.status = 'implemented'
        cr.decided_at = now()
        cr.resulting_baseline = new_baseline
        cr.save(update_fields=['status', 'decided_at', 'resulting_baseline', 'updated_at'])
        ScopeUtils._notify_requester(
            cr, cr.requested_by, 'Scope Change Request',
            title=f'Scope Change Request Approved: {cr.cr_number}',
            description=f'Scope Change Request {cr.cr_number} has been approved and implemented '
                        f'as Scope v{new_baseline.version_no}.',
        )

    @staticmethod
    @transaction.atomic
    def post_cr_rejection(cr_id):
        cr = ScopeChangeRequest.objects.select_related('requested_by').filter(pk=cr_id).first()
        if not cr:
            return
        cr.status = 'rejected'
        cr.decided_at = now()
        cr.save(update_fields=['status', 'decided_at', 'updated_at'])
        ScopeUtils._notify_requester(
            cr, cr.requested_by, 'Scope Change Request',
            title=f'Scope Change Request Rejected: {cr.cr_number}',
            description=f'Scope Change Request {cr.cr_number} has been rejected. Please review and resubmit.',
        )