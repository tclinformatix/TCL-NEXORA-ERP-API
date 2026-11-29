"""
Phase 6 · Part 1 — Stakeholder Management service layer (register + interest matrix).

Thin ViewSets delegate here. Holds the business logic for the stakeholder register
plus the ``interest-matrix`` aggregation that runs the pure
``engine_core.stakeholder.matrix`` functions. Communication plans, meetings, decision
logs, document review, comments/notifications and escalation arrive in Parts 2-5.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.contrib.contenttypes.models import ContentType
from django.utils.timezone import now

from audit.mixins import AuditLogMixin
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval,NOTIFICATION_APPROVAL_LINK_DICT
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from django.utils.text import capfirst
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project
from sync_consumer.utils import HRMServiceClient
from ..models import (
    Stakeholder, Comment, Mention, Notification,
    CommunicationPlan, CommunicationActivity,
    Meeting, MeetingAttendee, MeetingActionItem, DecisionLog,
    DocumentReview, DocumentSignature, StakeholderEscalation,
    Portfolio, Program
)
from ..models.stakeholder import (STAKEHOLDER_KIND_CHOICES,STAKEHOLDER_LEVEL_CHOICES,STAKEHOLDER_ROLE_CHOICES,INFLUENCE_INTEREST_CHOICES,
                                  QUADRANT_CHOICES,ENGAGEMENT_CHOICES,SENTIMENT_CHOICES,
                                  MEETING_STATUS_CHOICES,MEETING_TYPE_CHOICES,ACTION_ITEM_STATUS_CHOICES,
                                  DECISION_STATUS_CHOICES,DECISION_TYPE_CHOICES,
                                  ESCALATION_SEVERITY_CHOICES,ESCALATION_STATUS_CHOICES)
from ..models.risk import (RISK_LEVEL_CHOICES)
from ..common import build_object_history, generate_unique_code
from ..engine_core.stakeholder import matrix as stakeholder_matrix
from ..serializers.stakeholder_serializer import (
    StakeholderListSerializer, StakeholderDetailSerializer, StakeholderWriteSerializer,
    CommentSerializer, MentionSerializer, NotificationSerializer,
    CommunicationPlanSerializer, CommunicationActivitySerializer,
    MeetingListSerializer, MeetingDetailSerializer, MeetingWriteSerializer,
    MeetingAttendeeSerializer, MeetingActionItemSerializer,
    DecisionLogListSerializer, DecisionLogDetailSerializer, DecisionLogWriteSerializer,
    DocumentReviewListSerializer, DocumentReviewDetailSerializer, DocumentReviewWriteSerializer,
    DocumentSignatureSerializer, StakeholderEscalationSerializer,
)
from .notify import dispatch_notification
from snapshot.serializers import CompanyModelSnapshotListSerializer

import hashlib

import logging
from ..common import scope_project_queryset
from ..common import assert_project_in_scope, user_locations_for
logger = logging.getLogger(__name__)


class _BaseStakeholderUtils:
    """Shared request/company plumbing + audit helpers (mirrors _BaseRiskUtils)."""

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
        """The acting user's EmployeeModelSnapshot (None for non-employee/superuser sessions)."""
        emp_id = getattr(self.request.user, 'employee_id', None)
        if not emp_id:
            return None
        return EmployeeModelSnapshot.objects.filter(employee_id=emp_id).first()

    @staticmethod
    def _resolve_content_type(entity_type):
        """
        Resolve a ContentType from a model name. Accepts ``'app_label.model'`` or a
        bare ``'model'`` (preferring the planning app when the name is ambiguous), so
        any planning entity can be the comment/notification target.
        """
        if not entity_type:
            raise ValidationError("entity_type is required.")
        if '.' in entity_type:
            app_label, model = entity_type.split('.', 1)
            ct = ContentType.objects.filter(app_label=app_label, model=model.lower()).first()
        else:
            qs = ContentType.objects.filter(model=entity_type.lower())
            ct = qs.filter(app_label='planning_and_forecasting').first() or qs.first()
        if not ct:
            raise ValidationError(f"Unknown entity_type '{entity_type}'.")
        return ct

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


# ===================== Stakeholder register =====================
class StakeholderUtils(_BaseStakeholderUtils):

    def _get(self, stakeholder_id):
        obj = (Stakeholder.objects.select_related('company', 'employee', 'project', 'portfolio', 'program')
               .filter(pk=stakeholder_id, company__in=self.user_companies).first())
        if not obj:
            raise Stakeholder.DoesNotExist(f"Stakeholder {stakeholder_id} not found.")
        return obj

    @staticmethod
    def _apply_quadrant(stakeholder):
        """Derive the engagement quadrant from influence × interest (no save)."""
        stakeholder.quadrant = stakeholder_matrix.derive_quadrant(
            stakeholder.influence, stakeholder.interest)
        return stakeholder
    
    def utils(self):
        """MetadataBuilder contract: ``?static=true`` / ``?employee=true`` / ``?portfolio=true`` / ``?program=true`` (company of ``?project=<code>``)."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('stakeholder_kind', STAKEHOLDER_KIND_CHOICES)
            builder.add_choices('stakeholder_role', STAKEHOLDER_ROLE_CHOICES)
            builder.add_choices('stakeholder_influence', INFLUENCE_INTEREST_CHOICES)
            builder.add_choices('stakeholder_interest', INFLUENCE_INTEREST_CHOICES)
            builder.add_choices('stakeholder_engagement', ENGAGEMENT_CHOICES)
            builder.add_choices('stakeholder_sentiment', SENTIMENT_CHOICES)
            builder.add_companies(self.user_companies)
        if builder.wants('employee'):
            builder.require_project_company('project')
            builder.add_employees('employee', location_scoped=False, active_only=False)
        if builder.wants('portfolio'):
            builder.add_list('portfolio', Portfolio.objects.filter(company__id=builder.require_project_company('project')).order_by('name'),
                             ['id', 'code', 'name'], ['code', 'name'])
        if builder.wants('program'):
            builder.add_list('program', Program.objects.filter(company__id=builder.require_project_company('project')).order_by('name'),
                             ['id', 'code', 'name'], ['code', 'name'])
        return builder.build()

    def fetch(self):
        qs = (Stakeholder.objects.select_related('company', 'employee', 'project')
              .filter(company__in=self.user_companies))
        params = self.request.query_params
        project = params.get('project')
        if not project:
            raise ValidationError("Project is required")
        qs = scope_project_queryset(qs, project, self._user_locations)
        for field in ('level', 'stakeholder_kind', 'role', 'influence', 'interest',
                      'quadrant', 'sentiment'):
            value = params.get(field)
            if value and value != 'All':
                qs = qs.filter(**{field: value})
        search = params.get('search')
        if search:
            term = search.strip()
            qs = qs.filter(
                Q(external_name__icontains=term) | Q(external_org__icontains=term)
                | Q(employee__employee_full_name__icontains=term))
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(StakeholderListSerializer(page, many=True).data)

    def fetch_all_metrics(self):
        """Same filters as `fetch`, but returns the full unpaginated set (id/influence/interest/display_name)."""
        qs = (Stakeholder.objects.select_related('employee')
              .filter(company__in=self.user_companies))
        params = self.request.query_params
        project = params.get('project')
        if not project:
            raise ValidationError("Project is required")
        qs = scope_project_queryset(qs, project, self._user_locations)
        for field in ('level', 'stakeholder_kind', 'role', 'influence', 'interest',
                      'quadrant', 'sentiment'):
            value = params.get(field)
            if value and value != 'All':
                qs = qs.filter(**{field: value})
        search = params.get('search')
        if search:
            term = search.strip()
            qs = qs.filter(
                Q(external_name__icontains=term) | Q(external_org__icontains=term)
                | Q(employee__employee_full_name__icontains=term))
        qs = qs.order_by('-created_at')
        return [
            {'id': s.id, 'influence': s.influence, 'interest': s.interest, 'display_name': s.display_name}
            for s in qs
        ]

    def detail(self, stakeholder_id):
        return StakeholderDetailSerializer(self._get(stakeholder_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        serializer = StakeholderWriteSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(company=company)
        self._apply_quadrant(instance)
        instance.save(update_fields=['quadrant', 'updated_at'])
        self._log('CREATE', instance, operation=f"Stakeholder added ({instance.display_name})",
                  additional_context={'event': 'stakeholder_created', 'quadrant': instance.quadrant})
        return StakeholderDetailSerializer(instance).data

    @transaction.atomic
    def update(self, stakeholder_id, payload):
        obj = self._get(stakeholder_id)
        previous = StakeholderDetailSerializer(obj).data
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        serializer = StakeholderWriteSerializer(obj, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        # Re-derive the quadrant whenever influence or interest changes.
        if 'influence' in data or 'interest' in data:
            self._apply_quadrant(instance)
            instance.save(update_fields=['quadrant', 'updated_at'])
        self._log('UPDATE', instance, changes=self._changes(previous, StakeholderDetailSerializer(instance).data))
        return StakeholderDetailSerializer(instance).data

    @transaction.atomic
    def delete(self, stakeholder_id):
        obj = self._get(stakeholder_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Stakeholder deleted successfully."

    def history(self, stakeholder_id):
        obj = self._get(stakeholder_id)
        return build_object_history(obj, {'id': str(obj.id), 'name': obj.display_name,
                                          'quadrant': obj.quadrant})

    # ---- influence/interest matrix (read-only aggregation) ----
    def interest_matrix(self):
        """Aggregate the company's (optionally scoped) register into the quadrant grid."""
        params = self.request.query_params
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError("company_id is required.")
        self._require_company(company_id)
        company = CompanyModelSnapShot.objects.filter(pk=company_id).first()
        if not company:
            raise ValidationError(f"Company {company_id} not found.")

        qs = Stakeholder.objects.filter(company=company)
        scope = params.get('scope')
        ref = params.get('ref')
        if scope and ref:
            if scope == 'project':
                qs = qs.filter(Q(project__pk=ref) | Q(project__project_code=ref))
            elif scope in ('portfolio', 'program'):
                qs = qs.filter(**{f"{scope}__pk": ref})
            else:
                raise ValidationError("scope must be one of portfolio/program/project.")
        return stakeholder_matrix.build_interest_matrix(list(qs))


# ===================== Comments (generic, cross-phase) =====================
class CommentUtils(_BaseStakeholderUtils):
    """Generic threaded comments on any planning entity (`pf/comments`)."""

    def _get(self, comment_id):
        obj = Comment.objects.select_related('author', 'content_type').filter(pk=comment_id).first()
        if not obj:
            raise Comment.DoesNotExist(f"Comment {comment_id} not found.")
        return obj

    def fetch(self):
        params = self.request.query_params
        content_type = self._resolve_content_type(params.get('entity_type'))
        entity_id = params.get('entity_id')
        if not entity_id:
            raise ValidationError("entity_id is required.")
        qs = (Comment.objects.select_related('author', 'content_type')
              .filter(content_type=content_type, object_id=str(entity_id)).order_by('created_at'))
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(CommentSerializer(page, many=True).data)

    def detail(self, comment_id):
        return CommentSerializer(self._get(comment_id)).data

    @transaction.atomic
    def create(self, payload):
        content_type = self._resolve_content_type(payload.get('entity_type'))
        entity_id = payload.get('entity_id')
        if not entity_id:
            raise ValidationError("entity_id is required.")
        body = (payload.get('body') or '').strip()
        if not body:
            raise ValidationError("body is required.")

        parent = None
        parent_id = payload.get('parent_comment')
        if parent_id:
            parent = Comment.objects.filter(pk=parent_id, content_type=content_type,
                                            object_id=str(entity_id)).first()
            if not parent:
                raise ValidationError("parent_comment must be a comment on the same entity.")

        author = self._current_employee()
        comment = Comment.objects.create(
            content_type=content_type, object_id=str(entity_id), author=author,
            body=body, parent_comment=parent,
        )
        self._log('CREATE', comment, operation="Comment added",
                  additional_context={'event': 'comment_created', 'entity_type': content_type.model,
                                      'entity_id': str(entity_id)})

        # Fan out @mentions → Mention rows + notifications.
        self._process_mentions(comment, content_type, str(entity_id), payload.get('mentions'), author)
        return CommentSerializer(comment).data

    def _process_mentions(self, comment, content_type, object_id, mention_ids, author):
        if not mention_ids:
            return
        if not isinstance(mention_ids, (list, tuple)):
            mention_ids = [mention_ids]
        employees = EmployeeModelSnapshot.objects.filter(employee_id__in=[str(m) for m in mention_ids])
        for employee in employees:
            mention = Mention.objects.create(
                comment=comment, content_type=content_type, object_id=object_id,
                mentioned_employee=employee, created_by=author,
            )
            who = author.employee_full_name if author else 'Someone'
            dispatch_notification(
                recipient_employee=employee,
                title=f"{who} mentioned you",
                body=comment.body[:280],
                category='mention',
                content_object=comment,
            )
            logger.debug(f"Mention {mention.pk} → notification dispatched to {employee.employee_id}")

    @transaction.atomic
    def update(self, comment_id, payload):
        comment = self._get(comment_id)
        self._assert_author(comment)
        body = (payload.get('body') or '').strip()
        if not body:
            raise ValidationError("body is required.")
        previous = CommentSerializer(comment).data
        comment.body = body
        comment.is_edited = True
        comment.save(update_fields=['body', 'is_edited', 'updated_at'])
        self._log('UPDATE', comment, changes=self._changes(previous, CommentSerializer(comment).data))
        return CommentSerializer(comment).data

    @transaction.atomic
    def delete(self, comment_id):
        comment = self._get(comment_id)
        self._assert_author(comment)
        self._log('DELETE', comment)
        comment.delete()
        return "Comment deleted successfully."

    def _assert_author(self, comment):
        """Only the comment's author may edit/delete it (no-op if author unknown)."""
        author = self._current_employee()
        if comment.author_id and author and comment.author_id != author.pk:
            raise ValidationError("Only the comment's author can modify it.")


# ===================== Mentions (my @mentions) =====================
class MentionUtils(_BaseStakeholderUtils):
    """The acting employee's @mentions (`pf/mentions`)."""

    def _me_or_raise(self):
        me = self._current_employee()
        if not me:
            raise ValidationError("An employee profile is required to view mentions.")
        return me

    def _get(self, mention_id):
        me = self._me_or_raise()
        obj = Mention.objects.filter(pk=mention_id, mentioned_employee=me).first()
        if not obj:
            raise Mention.DoesNotExist(f"Mention {mention_id} not found.")
        return obj

    def fetch(self):
        me = self._me_or_raise()
        qs = (Mention.objects.select_related('mentioned_employee', 'content_type')
              .filter(mentioned_employee=me))
        if self.request.query_params.get('unread') in ('true', '1', 'True'):
            qs = qs.filter(is_read=False)
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(MentionSerializer(page, many=True).data)

    @transaction.atomic
    def mark_read(self, mention_id):
        mention = self._get(mention_id)
        if not mention.is_read:
            mention.is_read = True
            mention.save(update_fields=['is_read'])
        return MentionSerializer(mention).data


# ===================== Notifications (my ledger) =====================
class NotificationUtils(_BaseStakeholderUtils):
    """The acting employee's notification ledger (`pf/notifications`)."""

    def _me_or_raise(self):
        me = self._current_employee()
        if not me:
            raise ValidationError("An employee profile is required to view notifications.")
        return me

    def _get(self, notification_id):
        me = self._me_or_raise()
        obj = Notification.objects.filter(pk=notification_id, recipient_employee=me).first()
        if not obj:
            raise Notification.DoesNotExist(f"Notification {notification_id} not found.")
        return obj

    def fetch(self):
        me = self._me_or_raise()
        qs = Notification.objects.select_related('recipient_employee', 'content_type').filter(recipient_employee=me)
        params = self.request.query_params
        status_filter = params.get('status')
        if status_filter and status_filter != 'All':
            qs = qs.filter(status=status_filter)
        category = params.get('category')
        if category and category != 'All':
            qs = qs.filter(category=category)
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(NotificationSerializer(page, many=True).data)

    @transaction.atomic
    def mark_read(self, notification_id):
        notification = self._get(notification_id)
        if notification.status != 'read':
            notification.status = 'read'
            notification.read_at = now()
            notification.save(update_fields=['status', 'read_at'])
        return NotificationSerializer(notification).data


# ===================== Communication plans =====================
class CommunicationPlanUtils(_BaseStakeholderUtils):

    def _get(self, plan_id):
        obj = (CommunicationPlan.objects.select_related('company', 'project', 'owner')
               .filter(pk=plan_id, company__in=self.user_companies).first())
        if not obj:
            raise CommunicationPlan.DoesNotExist(f"Communication plan {plan_id} not found.")
        return obj

    def fetch(self):
        qs = (CommunicationPlan.objects.select_related('company', 'project')
              .filter(company__in=self.user_companies))
        params = self.request.query_params
        company_id = params.get('company_id')
        if company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        project = params.get('project')
        if project:
            qs = scope_project_queryset(qs, project, self._user_locations)
        level = params.get('level')
        if level and level != 'All':
            qs = qs.filter(level=level)
        search = params.get('search')
        if search:
            qs = qs.filter(Q(name__icontains=search.strip()) | Q(objective__icontains=search.strip()))
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(CommunicationPlanSerializer(page, many=True).data)

    def detail(self, plan_id):
        return CommunicationPlanSerializer(self._get(plan_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        serializer = CommunicationPlanSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(company=company)
        self._log('CREATE', instance, operation=f"Communication plan created ({instance.name})",
                  additional_context={'event': 'communication_plan_created'})
        return CommunicationPlanSerializer(instance).data

    @transaction.atomic
    def update(self, plan_id, payload):
        obj = self._get(plan_id)
        previous = CommunicationPlanSerializer(obj).data
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        serializer = CommunicationPlanSerializer(obj, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, CommunicationPlanSerializer(instance).data))
        return CommunicationPlanSerializer(instance).data

    @transaction.atomic
    def delete(self, plan_id):
        obj = self._get(plan_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Communication plan deleted successfully."

    def history(self, plan_id):
        obj = self._get(plan_id)
        return build_object_history(obj, {'id': str(obj.id), 'name': obj.name})


# ===================== Communication activities =====================
class CommunicationActivityUtils(_BaseStakeholderUtils):

    def _get_plan(self, plan_id):
        plan = CommunicationPlan.objects.filter(pk=plan_id, company__in=self.user_companies).first()
        if not plan:
            raise ValidationError("Communication plan not found or not accessible.")
        return plan

    def _get(self, activity_id):
        obj = (CommunicationActivity.objects.select_related('plan__company', 'owner')
               .prefetch_related('audience')
               .filter(pk=activity_id, plan__company__in=self.user_companies).first())
        if not obj:
            raise CommunicationActivity.DoesNotExist(f"Communication activity {activity_id} not found.")
        return obj

    def _validate_audience(self, plan, audience_ids):
        """Audience stakeholders must belong to the plan's company."""
        if not audience_ids:
            return
        bad = (Stakeholder.objects.filter(pk__in=audience_ids)
               .exclude(company=plan.company).exists())
        if bad:
            raise ValidationError("All audience stakeholders must belong to the plan's company.")

    def fetch(self, plan_id):
        plan = self._get_plan(plan_id)
        qs = plan.activities.select_related('owner').prefetch_related('audience').order_by('title')
        status_filter = self.request.query_params.get('status')
        if status_filter and status_filter != 'All':
            qs = qs.filter(status=status_filter)
        return CommunicationActivitySerializer(qs, many=True).data

    def detail(self, activity_id):
        return CommunicationActivitySerializer(self._get(activity_id)).data

    @transaction.atomic
    def create(self, payload):
        plan = self._get_plan(payload.get('plan'))
        self._validate_audience(plan, payload.get('audience'))
        serializer = CommunicationActivitySerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(plan=plan)
        self._log('CREATE', instance, operation=f"Communication activity added ({instance.title})",
                  additional_context={'event': 'communication_activity_created', 'plan': str(plan.pk)})
        return CommunicationActivitySerializer(instance).data

    @transaction.atomic
    def update(self, activity_id, payload):
        obj = self._get(activity_id)
        self._validate_audience(obj.plan, payload.get('audience'))
        previous = CommunicationActivitySerializer(obj).data
        serializer = CommunicationActivitySerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, CommunicationActivitySerializer(instance).data))
        return CommunicationActivitySerializer(instance).data

    @transaction.atomic
    def delete(self, activity_id):
        obj = self._get(activity_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Communication activity deleted successfully."

    def history(self, activity_id):
        obj = self._get(activity_id)
        return build_object_history(obj, {'id': str(obj.id), 'title': obj.title, 'status': obj.status})


# ===================== Meetings =====================
class MeetingUtils(_BaseStakeholderUtils):

    def _get(self, meeting_id):
        obj = (Meeting.objects.select_related('company', 'project', 'organizer')
               .filter(pk=meeting_id, company__in=self.user_companies).first())
        if not obj:
            raise Meeting.DoesNotExist(f"Meeting {meeting_id} not found.")
        return obj
    
    def utils(self):
        """MetadataBuilder contract: ``?static=true`` / ``?portfolio=true`` / ``?program=true`` (company of ``?project=<code>``)."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('meeting_type', MEETING_TYPE_CHOICES)
            builder.add_choices('meeting_status', MEETING_STATUS_CHOICES)
            builder.add_choices('risk_level', RISK_LEVEL_CHOICES)
            builder.add_companies(self.user_companies)
        if builder.wants('portfolio'):
            builder.add_list('portfolio', Portfolio.objects.filter(company__id=builder.require_project_company('project')).order_by('name'),
                             ['id', 'code', 'name'], ['code', 'name'])
        if builder.wants('program'):
            builder.add_list('program', Program.objects.filter(company__id=builder.require_project_company('project')).order_by('name'),
                             ['id', 'code', 'name'], ['code', 'name'])
        return builder.build()

    def fetch(self):
        qs = (Meeting.objects.select_related('company', 'project', 'organizer')
              .prefetch_related('attendees', 'action_items')
              .filter(company__in=self.user_companies))
        params = self.request.query_params
        project = params.get('project')
        if not project:
            raise ValidationError("Project is required")
        qs = scope_project_queryset(qs, project, self._user_locations)
        for field in ('level', 'meeting_type', 'status'):
            value = params.get(field)
            if value and value != 'All':
                qs = qs.filter(**{field: value})
        search = params.get('search')
        if search:
            qs = qs.filter(Q(title__icontains=search.strip()) | Q(agenda__icontains=search.strip()))
        qs = qs.order_by('-scheduled_at', '-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(MeetingListSerializer(page, many=True).data)

    def detail(self, meeting_id):
        return MeetingDetailSerializer(self._get(meeting_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        serializer = MeetingWriteSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(company=company)
        self._log('CREATE', instance, operation=f"Meeting scheduled ({instance.title})",
                  additional_context={'event': 'meeting_created', 'meeting_type': instance.meeting_type})
        return MeetingDetailSerializer(instance).data

    @transaction.atomic
    def update(self, meeting_id, payload):
        obj = self._get(meeting_id)
        previous = MeetingDetailSerializer(obj).data
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        serializer = MeetingWriteSerializer(obj, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, MeetingDetailSerializer(instance).data))
        return MeetingDetailSerializer(instance).data

    @transaction.atomic
    def delete(self, meeting_id):
        obj = self._get(meeting_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Meeting deleted successfully."

    def history(self, meeting_id):
        obj = self._get(meeting_id)
        return build_object_history(obj, {'id': str(obj.id), 'title': obj.title, 'status': obj.status})


# ===================== Meeting attendees =====================
class MeetingAttendeeUtils(_BaseStakeholderUtils):

    def _get_meeting(self, meeting_id):
        meeting = Meeting.objects.filter(pk=meeting_id, company__in=self.user_companies).first()
        if not meeting:
            raise ValidationError("Meeting not found or not accessible.")
        return meeting

    def _get(self, attendee_id):
        obj = (MeetingAttendee.objects.select_related('meeting__company', 'employee', 'stakeholder')
               .filter(pk=attendee_id, meeting__company__in=self.user_companies).first())
        if not obj:
            raise MeetingAttendee.DoesNotExist(f"Meeting attendee {attendee_id} not found.")
        return obj

    def fetch(self, meeting_id):
        meeting = self._get_meeting(meeting_id)
        qs = meeting.attendees.select_related('employee', 'stakeholder').order_by('created_at')
        return MeetingAttendeeSerializer(qs, many=True).data

    def detail(self, attendee_id):
        return MeetingAttendeeSerializer(self._get(attendee_id)).data

    @transaction.atomic
    def create(self, payload):
        meeting = self._get_meeting(payload.get('meeting'))
        if not payload.get('employee') and not payload.get('stakeholder'):
            raise ValidationError("An attendee must reference an employee or a stakeholder.")
        serializer = MeetingAttendeeSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(meeting=meeting)
        self._log('CREATE', instance, operation="Meeting attendee added",
                  additional_context={'event': 'meeting_attendee_added', 'meeting': str(meeting.pk)})
        return MeetingAttendeeSerializer(instance).data

    @transaction.atomic
    def update(self, attendee_id, payload):
        obj = self._get(attendee_id)
        previous = MeetingAttendeeSerializer(obj).data
        serializer = MeetingAttendeeSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, MeetingAttendeeSerializer(instance).data))
        return MeetingAttendeeSerializer(instance).data

    @transaction.atomic
    def delete(self, attendee_id):
        obj = self._get(attendee_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Meeting attendee removed successfully."


# ===================== Meeting action items =====================
class MeetingActionItemUtils(_BaseStakeholderUtils):

    def _get_meeting(self, meeting_id):
        meeting = Meeting.objects.filter(pk=meeting_id, company__in=self.user_companies).first()
        if not meeting:
            raise ValidationError("Meeting not found or not accessible.")
        return meeting
    
    def utils(self):
        """MetadataBuilder contract: ``?static=true`` / ``?employee=true`` (company of ``?project=<code>``)."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('action_item_status', ACTION_ITEM_STATUS_CHOICES)
            builder.add_companies(self.user_companies)
        if builder.wants('employee'):
            builder.require_project_company('project')
            builder.add_employees('employee', location_scoped=False, active_only=False)
        return builder.build()

    def _get(self, item_id):
        obj = (MeetingActionItem.objects.select_related('meeting__company', 'owner', 'linked_risk', 'linked_issue')
               .filter(pk=item_id, meeting__company__in=self.user_companies).first())
        if not obj:
            raise MeetingActionItem.DoesNotExist(f"Meeting action item {item_id} not found.")
        return obj

    def fetch(self, meeting_id):
        meeting = self._get_meeting(meeting_id)
        qs = meeting.action_items.select_related('owner', 'linked_risk', 'linked_issue').order_by('due_date')
        status_filter = self.request.query_params.get('status')
        if status_filter and status_filter != 'All':
            qs = qs.filter(status=status_filter)
        return MeetingActionItemSerializer(qs, many=True).data

    def detail(self, item_id):
        return MeetingActionItemSerializer(self._get(item_id)).data

    @transaction.atomic
    def create(self, payload):
        meeting = self._get_meeting(payload.get('meeting'))
        serializer = MeetingActionItemSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(meeting=meeting)
        self._log('CREATE', instance, operation="Action item added",
                  additional_context={'event': 'action_item_created', 'meeting': str(meeting.pk)})
        return MeetingActionItemSerializer(instance).data

    @transaction.atomic
    def update(self, item_id, payload):
        obj = self._get(item_id)
        previous = MeetingActionItemSerializer(obj).data
        serializer = MeetingActionItemSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, MeetingActionItemSerializer(instance).data))
        return MeetingActionItemSerializer(instance).data

    @transaction.atomic
    def delete(self, item_id):
        obj = self._get(item_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Meeting action item deleted successfully."

    def history(self, item_id):
        obj = self._get(item_id)
        return build_object_history(obj, {'id': str(obj.id), 'description': obj.description, 'status': obj.status})


# ===================== Decision log =====================
class DecisionLogUtils(_BaseStakeholderUtils):

    def __init__(self, request):
        super().__init__(request)
        self.erp_signatory_approval_utils = ERPSignatoryApprovalUtils(request)

    def _get(self, decision_id):
        obj = (DecisionLog.objects.select_related('company', 'project', 'decided_by', 'linked_meeting')
               .filter(pk=decision_id, company__in=self.user_companies).first())
        if not obj:
            raise DecisionLog.DoesNotExist(f"Decision {decision_id} not found.")
        return obj
    
    def utils(self):
        """MetadataBuilder contract: ``?static=true`` / ``?meetings=true`` (company of ``?project=<code>``)."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('decision_type_choice', DECISION_TYPE_CHOICES)
            builder.add_choices('decision_status_choice', DECISION_STATUS_CHOICES)
            builder.add_choices('risk_level', RISK_LEVEL_CHOICES)
            builder.add_companies(self.user_companies)
        if builder.wants('meetings'):
            builder.add_list('meetings', Meeting.objects.filter(company__id=builder.require_project_company('project')).order_by('-created_at'),
                             ['id', 'title'], ['title'])
        return builder.build()

    def fetch(self):
        qs = (DecisionLog.objects.select_related('company', 'project', 'decided_by')
              .filter(company__in=self.user_companies))
        params = self.request.query_params
        project = params.get('project')
        if not project:
            raise ValidationError("Project is required")
        qs = scope_project_queryset(qs, project, self._user_locations)
        for field in ('level', 'decision_type', 'status'):
            value = params.get(field)
            if value and value != 'All':
                qs = qs.filter(**{field: value})
        search = params.get('search')
        if search:
            qs = qs.filter(Q(title__icontains=search.strip()) | Q(decision_ref__icontains=search.strip()))
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(DecisionLogListSerializer(page, many=True).data)

    def detail(self, decision_id):
        return DecisionLogDetailSerializer(self._get(decision_id),context={'request':self.request}).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        serializer = DecisionLogWriteSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        decision_ref = payload.get('decision_ref') or generate_unique_code(
            DecisionLog, company, 'DEC', field='decision_ref')
        instance = serializer.save(company=company, decision_ref=decision_ref)
        self._log('CREATE', instance, operation=f"Decision logged ({instance.decision_ref})",
                  additional_context={'event': 'decision_created', 'decision_type': instance.decision_type})
        return DecisionLogDetailSerializer(instance,context={'request':self.request}).data

    @transaction.atomic
    def update(self, decision_id, payload):
        obj = self._get(decision_id)
        previous = DecisionLogDetailSerializer(obj,context={'request':self.request}).data
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        serializer = DecisionLogWriteSerializer(obj, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, DecisionLogDetailSerializer(instance,context={'request':self.request}).data))
        return DecisionLogDetailSerializer(instance,context={'request':self.request}).data

    @transaction.atomic
    def delete(self, decision_id):
        obj = self._get(decision_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Decision deleted successfully."

    @transaction.atomic
    def submit(self, decision_id):
        """Route a proposed decision through the generic Signatory Engine for approval."""
        decision = self._get(decision_id)
        if decision.status != 'proposed':
            raise ValidationError(f"Only a 'proposed' decision can be submitted (currently '{decision.status}').")

        decision.status = 'pending'
        decision.save()
        content_type = SystemManager._get_content_type("DecisionLog")
        try:
            engine = ERPSignatoryEngine.objects.get(company=decision.company, task_content_type=content_type)
        except ERPSignatoryEngine.DoesNotExist:
            raise ValidationError("No signatory engine is configured for Decision approval for this company.")

        has_previous_approvals = ERPSignatoryApproval.all_objects.filter(
            task_content_type=content_type, task_object_id=str(decision.pk),
        ).exists()
        if has_previous_approvals:
            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            title = f'Decision Log Approval Required for the Risk: {decision.decision_ref}'
            description = f'Decision Log for the Risk: "{decision.decision_ref}" requires approval.'
            ERPSignatoryApproval.reset_all_approvals(decision)
            ERPSignatoryApproval.notify_current_layer(decision, title, description, model_name)
        else:
            self.erp_signatory_approval_utils.create_approvals_for_task({
                'signatory_engine_id': engine.pk,
                'task_object_id': decision.pk,
                'model_name': 'DecisionLog',
            })
        self._log('UPDATE', decision, operation="Decision submitted for approval",
                  additional_context={'event': 'decision_submitted'})
        return {
            'decision_id': str(decision.pk), 'status': decision.status,
            'approval_status': ERPSignatoryApproval.get_task_status(decision),
        }
    
    @staticmethod
    def get_main_status(task_object_id):
        dlog = DecisionLog.objects.get(pk=task_object_id)
        return dlog.status.lower()
    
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

    @transaction.atomic
    def supersede(self, decision_id, payload):
        """Mark a decision superseded by a newer one (links old → new)."""
        decision = self._get(decision_id)
        new_id = payload.get('superseded_by') or payload.get('superseding_decision')
        if not new_id:
            raise ValidationError("superseded_by (the new decision id) is required.")
        new_decision = DecisionLog.objects.filter(pk=new_id, company__in=self.user_companies).first()
        if not new_decision:
            raise ValidationError("The superseding decision was not found or is not accessible.")
        if str(new_decision.pk) == str(decision.pk):
            raise ValidationError("A decision cannot supersede itself.")
        decision.superseded_by = new_decision
        decision.status = 'superseded'
        decision.save(update_fields=['superseded_by', 'status', 'updated_at'])
        self._log('UPDATE', decision, operation=f"Decision superseded by {new_decision.decision_ref}",
                  additional_context={'event': 'decision_superseded', 'superseded_by': str(new_decision.pk)})
        return DecisionLogDetailSerializer(decision,context={'request':self.request}).data

    def history(self, decision_id):
        obj = self._get(decision_id)
        return build_object_history(obj, {'id': str(obj.id), 'decision_ref': obj.decision_ref,
                                          'title': obj.title, 'status': obj.status})

    # ---- signatory post-resolution hooks (system-triggered) ----
    @staticmethod
    def get_main_status(task_object_id):
        decision_log = DecisionLog.objects.get(pk=task_object_id)
        return decision_log.status.lower()
    
    @staticmethod
    @transaction.atomic
    def post_decision_approval(decision_id):
        decision = DecisionLog.objects.filter(pk=decision_id).first()
        if not decision:
            return
        decision.status = 'approved'
        decision.save(update_fields=['status', 'updated_at'])
        DecisionLogUtils._notify_requester(
            decision, decision.created_by, 'Decision Log',
            title=f'Decision Log Approved: {decision.title}',
            description=f'Decision Log "{decision.title}" has been approved.',
        )

    @staticmethod
    @transaction.atomic
    def post_decision_rejection(decision_id):
        decision = DecisionLog.objects.filter(pk=decision_id).first()
        if not decision:
            return
        decision.status = 'rejected'
        decision.save(update_fields=['status', 'updated_at'])
        DecisionLogUtils._notify_requester(
            decision, decision.created_by, 'Decision Log',
            title=f'Decision Log Rejected: {decision.title}',
            description=f'Decision Log "{decision.title}" has been rejected.',
        )

# ===================== Document review & per-document signatures =====================
class DocumentReviewUtils(_BaseStakeholderUtils):

    TERMINAL_STATUSES = {'signed', 'rejected'}

    def _client_ip(self):
        xff = self.request.META.get('HTTP_X_FORWARDED_FOR')
        if xff:
            return xff.split(',')[0].strip()
        return self.request.META.get('REMOTE_ADDR')

    def _get(self, review_id):
        obj = (DocumentReview.objects.select_related('company', 'project', 'initiated_by')
               .prefetch_related('signatures__signer')
               .filter(pk=review_id, company__in=self.user_companies).first())
        if not obj:
            raise DocumentReview.DoesNotExist(f"Document review {review_id} not found.")
        return obj

    def fetch(self):
        qs = (DocumentReview.objects.select_related('company', 'project', 'initiated_by')
              .filter(company__in=self.user_companies))
        params = self.request.query_params
        company_id = params.get('company_id')
        if company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        project = params.get('project')
        if project:
            qs = scope_project_queryset(qs, project, self._user_locations)
        for field in ('level', 'review_type', 'status'):
            value = params.get(field)
            if value and value != 'All':
                qs = qs.filter(**{field: value})
        search = params.get('search')
        if search:
            qs = qs.filter(Q(title__icontains=search.strip()) | Q(document_ref__icontains=search.strip()))
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(DocumentReviewListSerializer(page, many=True).data)

    def detail(self, review_id):
        return DocumentReviewDetailSerializer(self._get(review_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        serializer = DocumentReviewWriteSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(company=company)
        self._log('CREATE', instance, operation=f"Document review created ({instance.title})",
                  additional_context={'event': 'document_review_created', 'review_type': instance.review_type})
        return DocumentReviewDetailSerializer(instance).data

    @transaction.atomic
    def update(self, review_id, payload):
        obj = self._get(review_id)
        if obj.status in self.TERMINAL_STATUSES:
            raise ValidationError(f"A {obj.status} document review can no longer be edited.")
        previous = DocumentReviewDetailSerializer(obj).data
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        serializer = DocumentReviewWriteSerializer(obj, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, DocumentReviewDetailSerializer(instance).data))
        return DocumentReviewDetailSerializer(instance).data

    @transaction.atomic
    def delete(self, review_id):
        obj = self._get(review_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Document review deleted successfully."

    @transaction.atomic
    def request_signatures(self, review_id, payload):
        """Open a per-document multi-signer flow: create pending signatures + notify signers."""
        review = self._get(review_id)
        if review.status in self.TERMINAL_STATUSES:
            raise ValidationError(f"Document review is already {review.status}.")
        signer_ids = payload.get('signers') or []
        if not isinstance(signer_ids, (list, tuple)) or not signer_ids:
            raise ValidationError("A non-empty 'signers' list (employee ids) is required.")
        signers = list(EmployeeModelSnapshot.objects.filter(employee_id__in=[str(s) for s in signer_ids]))
        if not signers:
            raise ValidationError("None of the supplied signers were found.")

        created = 0
        link = (f"project-management/stakeholder-management/document-reviews/"
                f"{review.pk}?company_id={review.company_id}")
        for signer in signers:
            signature, was_created = DocumentSignature.objects.get_or_create(
                review=review, signer=signer, defaults={'signature_status': 'pending'})
            if was_created:
                created += 1
                dispatch_notification(
                    recipient_employee=signer,
                    title=f"Signature requested: {review.title}",
                    body=f"You are requested to sign '{review.title}' (v{review.version}).",
                    category='approval', link=link, content_object=review,
                )
        review.status = 'in_review'
        review.save(update_fields=['status', 'updated_at'])
        self._log('UPDATE', review, operation="Signatures requested",
                  additional_context={'event': 'document_signatures_requested', 'signers_added': created})
        return DocumentReviewDetailSerializer(review).data

    def _my_signature(self, review):
        me = self._current_employee()
        if not me:
            raise ValidationError("An employee profile is required to sign.")
        signature = DocumentSignature.objects.filter(review=review, signer=me).first()
        if not signature:
            raise ValidationError("You are not a designated signer on this document.")
        return me, signature

    @transaction.atomic
    def sign(self, review_id, payload):
        """Record the acting signer's signature with an integrity hash; finalise when all sign."""
        review = self._get(review_id)
        if review.status in self.TERMINAL_STATUSES:
            raise ValidationError(f"Document review is already {review.status}.")
        me, signature = self._my_signature(review)
        if signature.signature_status == 'signed':
            raise ValidationError("You have already signed this document.")

        signed_at = now()
        digest_source = f"{review.document_ref}|{review.version}|{me.employee_id}|{signed_at.isoformat()}"
        signature.signature_hash = hashlib.sha256(digest_source.encode('utf-8')).hexdigest()
        signature.signature_status = 'signed'
        signature.signed_at = signed_at
        signature.ip_address = self._client_ip()
        if payload.get('comments'):
            signature.comments = payload.get('comments')
        signature.save(update_fields=['signature_hash', 'signature_status', 'signed_at',
                                      'ip_address', 'comments', 'updated_at'])

        # Finalise the review when every signer has signed (and none declined).
        statuses = set(review.signatures.values_list('signature_status', flat=True))
        if statuses == {'signed'}:
            review.status = 'signed'
            review.save(update_fields=['status', 'updated_at'])

        self._log('APPROVE', review, operation="Document signed",
                  additional_context={'event': 'document_signed', 'signature_hash': signature.signature_hash,
                                      'document_ref': review.document_ref, 'version': review.version,
                                      'signer': me.employee_id})
        return DocumentReviewDetailSerializer(review).data

    @transaction.atomic
    def decline(self, review_id, payload):
        """The acting signer declines; the whole review is rejected."""
        review = self._get(review_id)
        if review.status in self.TERMINAL_STATUSES:
            raise ValidationError(f"Document review is already {review.status}.")
        me, signature = self._my_signature(review)
        signature.signature_status = 'declined'
        signature.comments = payload.get('comments') or signature.comments
        signature.save(update_fields=['signature_status', 'comments', 'updated_at'])
        review.status = 'rejected'
        review.save(update_fields=['status', 'updated_at'])
        self._log('REJECT', review, operation="Document sign-off declined",
                  additional_context={'event': 'document_declined', 'signer': me.employee_id})
        return DocumentReviewDetailSerializer(review).data

    def history(self, review_id):
        obj = self._get(review_id)
        return build_object_history(obj, {'id': str(obj.id), 'title': obj.title,
                                          'version': obj.version, 'status': obj.status})


# ===================== Stakeholder escalation =====================
class StakeholderEscalationUtils(_BaseStakeholderUtils):

    def _get(self, escalation_id):
        obj = (StakeholderEscalation.objects.select_related('company', 'project', 'raised_by', 'escalated_to')
               .filter(pk=escalation_id, company__in=self.user_companies).first())
        if not obj:
            raise StakeholderEscalation.DoesNotExist(f"Escalation {escalation_id} not found.")
        return obj
    
    def utils(self):
        """
        MetadataBuilder contract: ``?static=true`` -> choices and ``companies``;
        ``employee`` / ``meeting`` / ``portfolio`` / ``program`` -> the company of
        ``?project=<code>``, paged; ``decision_logs`` needs ``meeting_id``.
        """
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('risk_level', RISK_LEVEL_CHOICES)
            builder.add_choices('escalation_severity_choice', ESCALATION_SEVERITY_CHOICES)
            builder.add_choices('escalation_status_choice', ESCALATION_STATUS_CHOICES)
            builder.add_companies(self.user_companies)
        if builder.wants('employee'):
            builder.require_project_company('project')
            builder.add_employees('employee', location_scoped=False, active_only=False)
        if builder.wants('meeting'):
            builder.add_list('meeting', Meeting.objects.filter(company__id=builder.require_project_company('project')).order_by('-created_at'),
                             ['id', 'title'], ['title'])
        if builder.wants('portfolio'):
            builder.add_list('portfolio', Portfolio.objects.filter(company__id=builder.require_project_company('project')).order_by('name'),
                             ['id', 'code', 'name'], ['code', 'name'])
        if builder.wants('program'):
            builder.add_list('program', Program.objects.filter(company__id=builder.require_project_company('project')).order_by('name'),
                             ['id', 'code', 'name'], ['code', 'name'])
        if builder.wants('decision_logs'):
            builder.add_list('decision_logs',
                             DecisionLog.objects.filter(linked_meeting__id=builder.required_param('meeting_id', 'Meeting'))
                             .order_by('-created_at'),
                             ['id', 'title'], ['title'])
        return builder.build()

    def fetch(self):
        qs = (StakeholderEscalation.objects.select_related('company', 'project', 'raised_by', 'escalated_to')
              .filter(company__in=self.user_companies))
        params = self.request.query_params
        project = params.get('project')
        if not project:
            raise ValidationError("Project is required")
        qs = scope_project_queryset(qs, project, self._user_locations)
        for field in ('level', 'severity', 'status'):
            value = params.get(field)
            if value and value != 'All':
                qs = qs.filter(**{field: value})
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(StakeholderEscalationSerializer(page, many=True).data)

    def detail(self, escalation_id):
        return StakeholderEscalationSerializer(self._get(escalation_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload)
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        if not data.get('escalated_to'):
            raise ValidationError("escalated_to (employee) is required.")
        if not (data.get('reason') or '').strip():
            raise ValidationError("A reason is required to raise an escalation.")
        serializer = StakeholderEscalationSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(company=company)
        self._log('CREATE', instance, operation="Stakeholder escalation raised",
                  additional_context={'event': 'stakeholder_escalation_created', 'severity': instance.severity})
        self._notify_target(instance)
        return StakeholderEscalationSerializer(instance).data

    def _notify_target(self, escalation):
        if escalation.escalated_to_id:
            link = (f"project-management/stakeholder-management/escalations/"
                    f"{escalation.pk}?company_id={escalation.company_id}")
            dispatch_notification(
                recipient_employee=escalation.escalated_to,
                title=f"Escalation ({escalation.severity})",
                body=escalation.reason, category='escalation', link=link, content_object=escalation,
            )

    @transaction.atomic
    def update(self, escalation_id, payload):
        obj = self._get(escalation_id)
        previous = StakeholderEscalationSerializer(obj).data
        data = dict(payload)
        if data.get('project'):
            data['project'] = self._resolve_project(data['project']).pk
        serializer = StakeholderEscalationSerializer(obj, data=data, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, StakeholderEscalationSerializer(instance).data))
        return StakeholderEscalationSerializer(instance).data

    @transaction.atomic
    def acknowledge(self, escalation_id):
        obj = self._get(escalation_id)
        if obj.status == 'open':
            obj.status = 'acknowledged'
            obj.save(update_fields=['status', 'updated_at'])
            self._log('UPDATE', obj, operation="Escalation acknowledged",
                      additional_context={'event': 'escalation_acknowledged'})
        return StakeholderEscalationSerializer(obj).data

    @transaction.atomic
    def resolve(self, escalation_id, payload):
        obj = self._get(escalation_id)
        resolution = (payload.get('resolution') or '').strip()
        if not resolution:
            raise ValidationError("A resolution note is required to resolve an escalation.")
        obj.status = 'resolved'
        obj.resolution = resolution
        obj.resolved_at = now()
        obj.save(update_fields=['status', 'resolution', 'resolved_at', 'updated_at'])
        self._log('UPDATE', obj, operation="Escalation resolved",
                  additional_context={'event': 'escalation_resolved'})
        return StakeholderEscalationSerializer(obj).data

    @transaction.atomic
    def delete(self, escalation_id):
        obj = self._get(escalation_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Escalation deleted successfully."

    def history(self, escalation_id):
        obj = self._get(escalation_id)
        return build_object_history(obj, {'id': str(obj.id), 'severity': obj.severity, 'status': obj.status})