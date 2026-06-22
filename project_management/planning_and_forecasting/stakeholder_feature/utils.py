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
from system_manager.utils.system_manager_utils import SystemManager

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from project_management.models import Project

from ..models import (
    Stakeholder, Comment, Mention, Notification,
    CommunicationPlan, CommunicationActivity,
)
from ..common import build_object_history
from ..engine_core.stakeholder import matrix as stakeholder_matrix
from ..serializers.stakeholder_serializer import (
    StakeholderListSerializer, StakeholderDetailSerializer, StakeholderWriteSerializer,
    CommentSerializer, MentionSerializer, NotificationSerializer,
    CommunicationPlanSerializer, CommunicationActivitySerializer,
)
from .notify import dispatch_notification

import logging
logger = logging.getLogger(__name__)


class _BaseStakeholderUtils:
    """Shared request/company plumbing + audit helpers (mirrors _BaseRiskUtils)."""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company, self.user_companies = UserAccessServiceUtils(request).get_user_company()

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
        company = self._project_company(project)
        if company:
            SystemManager._check_user_company_permission(self.user_companies, company.pk)
        return project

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

    def fetch(self):
        qs = (Stakeholder.objects.select_related('company', 'employee', 'project')
              .filter(company__in=self.user_companies))
        params = self.request.query_params
        company_id = params.get('company_id')
        if company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        project = params.get('project')
        if project:
            qs = qs.filter(Q(project__pk=project) | Q(project__project_code=project))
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
            qs = qs.filter(Q(project__pk=project) | Q(project__project_code=project))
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
