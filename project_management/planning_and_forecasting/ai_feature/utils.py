"""
Phase 10 · Chunk 1 — AI Forecast Engine config service layer.

The config layer governs the **swap point** of the whole engine:
- ``FeatureSetUtils``            — feature-store definitions (global, like ReportDefinition).
- ``ForecastModelRegistryUtils`` — which strategy is active per (target, company); the
  statistical↔ML swap. ``activate`` enforces unique-active (target, company) and emits the
  key governance audit event ``"Forecast strategy changed"``.
- ``AIAlertRuleUtils``           — company-scoped early-warning thresholds.

Feature building, prediction, insights and accuracy hang off these tables in later
chunks. Feature slug ``pf-ai`` (view + ``configure`` + ``run``).
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils.timezone import now

from audit.mixins import AuditLogMixin
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager

from snapshot.models import EmployeeModelSnapshot, CompanyModelSnapShot

from ..models import FeatureSet, ForecastModelRegistry, AIAlertRule
from ..common import build_object_history
from ..serializers.ai_serializer import (
    FeatureSetListSerializer, FeatureSetDetailSerializer, FeatureSetWriteSerializer,
    ForecastModelRegistryListSerializer, ForecastModelRegistryDetailSerializer,
    ForecastModelRegistryWriteSerializer,
    AIAlertRuleListSerializer, AIAlertRuleDetailSerializer, AIAlertRuleWriteSerializer,
)

import logging
logger = logging.getLogger(__name__)


class _BaseAIUtils:
    """Shared request/company plumbing + audit helpers (mirrors _BaseReportUtils)."""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        if request is not None:
            self.user_company, self.user_companies = UserAccessServiceUtils(request).get_user_company()
        else:
            # System/Celery context — no acting user; reads are caller-scoped explicitly.
            self.user_company, self.user_companies = None, []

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
            raise ValidationError("company_id is required.")
        SystemManager._check_user_company_permission(self.user_companies, company_id)

    def _resolve_company(self, company_id):
        self._require_company(company_id)
        company = CompanyModelSnapShot.objects.filter(pk=company_id).first()
        if not company:
            raise ValidationError(f"Company {company_id} not found.")
        return company


class FeatureSetUtils(_BaseAIUtils):
    """Feature-store definitions CRUD. Codes are global (not company-scoped)."""

    def _get(self, feature_set_id):
        obj = FeatureSet.objects.filter(pk=feature_set_id).first()
        if not obj:
            raise FeatureSet.DoesNotExist(f"Feature set {feature_set_id} not found.")
        return obj

    def fetch(self):
        qs = FeatureSet.objects.all()
        params = self.request.query_params
        target = params.get('target')
        if target:
            qs = qs.filter(target=target)
        is_active = params.get('is_active')
        if is_active in ('true', 'false'):
            qs = qs.filter(is_active=(is_active == 'true'))
        search = params.get('search')
        if search:
            qs = qs.filter(Q(code__icontains=search.strip()) | Q(name__icontains=search.strip()))
        qs = qs.order_by('target', 'code')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(FeatureSetListSerializer(page, many=True).data)

    def get(self, feature_set_id):
        return FeatureSetDetailSerializer(self._get(feature_set_id)).data

    @transaction.atomic
    def create(self, payload):
        serializer = FeatureSetWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save(created_by=self._current_employee())
        self._log('CREATE', obj, operation=f"Feature set '{obj.code}' created")
        return FeatureSetDetailSerializer(obj).data

    @transaction.atomic
    def update(self, feature_set_id, payload):
        obj = self._get(feature_set_id)
        old = self.audit_logger._get_instance_data(obj)
        serializer = FeatureSetWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save()
        new = self.audit_logger._get_instance_data(obj)
        self._log('UPDATE', obj, changes=self._changes(old, new),
                  operation=f"Feature set '{obj.code}' updated")
        return FeatureSetDetailSerializer(obj).data

    @transaction.atomic
    def delete(self, feature_set_id):
        obj = self._get(feature_set_id)
        code = obj.code
        self._log('DELETE', obj, operation=f"Feature set '{code}' deleted")
        obj.delete()
        return {'message': f"Feature set '{code}' deleted."}

    def rebuild(self, feature_set_id, payload):
        """
        Queue an async feature-vector rebuild for a scope (``scope_ref`` required).
        Data is auto-collected from module facts — this only triggers collection.
        """
        obj = self._get(feature_set_id)
        scope_ref = (payload.get('scope_ref') or payload.get('scope') or '').strip()
        if not scope_ref:
            raise ValidationError("scope_ref is required.")
        as_of = payload.get('as_of')
        from ..tasks import build_features_task

        def _enqueue():
            build_features_task.delay(obj.code, scope_ref, as_of)
        transaction.on_commit(_enqueue)
        self._log('GENERATE', obj, operation=f"Feature build queued for '{obj.code}'",
                  additional_context={'event': 'feature_build', 'feature_set': obj.code,
                                      'scope_ref': scope_ref, 'as_of': as_of})
        return {'message': f"Feature build queued for '{obj.code}'.",
                'feature_set': obj.code, 'scope_ref': scope_ref}

    def history(self, feature_set_id):
        obj = self._get(feature_set_id)
        return build_object_history(obj, {'id': str(obj.id), 'code': obj.code})


class ForecastModelRegistryUtils(_BaseAIUtils):
    """
    Strategy selection per (target, company). New rows are created **inactive**;
    ``activate`` makes one live and deactivates the prior active row for the same
    (target, company) in one transaction (unique-active invariant) and audits the
    swap. A null ``company`` is the global default.
    """

    def _get(self, registry_id):
        obj = ForecastModelRegistry.objects.select_related('company').filter(pk=registry_id).first()
        if not obj:
            raise ForecastModelRegistry.DoesNotExist(f"Model registry {registry_id} not found.")
        return obj

    def _resolve_optional_company(self, payload):
        company_id = payload.get('company') or payload.get('company_id')
        if not company_id:
            return None
        return self._resolve_company(company_id)

    def fetch(self):
        qs = ForecastModelRegistry.objects.select_related('company')
        params = self.request.query_params
        target = params.get('target')
        if target:
            qs = qs.filter(target=target)
        company_id = params.get('company_id')
        if company_id == 'global':
            qs = qs.filter(company__isnull=True)
        elif company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        is_active = params.get('is_active')
        if is_active in ('true', 'false'):
            qs = qs.filter(is_active=(is_active == 'true'))
        qs = qs.order_by('target', 'company', '-activated_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(
            ForecastModelRegistryListSerializer(page, many=True).data)

    def get(self, registry_id):
        return ForecastModelRegistryDetailSerializer(self._get(registry_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_optional_company(payload)
        serializer = ForecastModelRegistryWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        # New rows land inactive; the explicit `activate` step is the audited swap.
        obj = serializer.save(company=company, is_active=False)
        self._log('CREATE', obj,
                  operation=f"Model registry row for '{obj.target}' created ({obj.strategy_code})",
                  additional_context={'event': 'model_registry_create', 'target': obj.target,
                                      'strategy': obj.strategy_code, 'kind': obj.strategy_kind})
        return ForecastModelRegistryDetailSerializer(obj).data

    @transaction.atomic
    def update(self, registry_id, payload):
        obj = self._get(registry_id)
        old = self.audit_logger._get_instance_data(obj)
        # company and is_active are not editable here (company is identity; is_active via activate).
        payload.pop('company', None)
        payload.pop('company_id', None)
        serializer = ForecastModelRegistryWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save()
        new = self.audit_logger._get_instance_data(obj)
        self._log('UPDATE', obj, changes=self._changes(old, new),
                  operation=f"Model registry row '{obj.target}' updated")
        return ForecastModelRegistryDetailSerializer(obj).data

    @transaction.atomic
    def activate(self, registry_id):
        """
        Make this strategy the active one for its (target, company); deactivate the
        prior active row. Emits the governance audit ``"Forecast strategy changed"``.
        """
        obj = self._get(registry_id)
        prior = (ForecastModelRegistry.objects
                 .filter(target=obj.target, company=obj.company, is_active=True)
                 .exclude(pk=obj.pk).first())
        from_strategy = prior.strategy_code if prior else None
        if prior:
            prior.is_active = False
            prior.save(update_fields=['is_active', 'updated_at'])

        if not obj.is_active or not obj.activated_at:
            obj.is_active = True
            obj.activated_at = now()
            obj.activated_by = self._current_employee()
            obj.save(update_fields=['is_active', 'activated_at', 'activated_by', 'updated_at'])

        self._log('UPDATE', obj, operation="Forecast strategy changed",
                  additional_context={'event': 'strategy_activation', 'target': obj.target,
                                      'company': obj.company_id, 'from_strategy': from_strategy,
                                      'to_strategy': obj.strategy_code, 'kind': obj.strategy_kind,
                                      'version': obj.version})
        return ForecastModelRegistryDetailSerializer(obj).data

    @transaction.atomic
    def delete(self, registry_id):
        obj = self._get(registry_id)
        target = obj.target
        self._log('DELETE', obj, operation=f"Model registry row '{target}' deleted")
        obj.delete()
        return {'message': f"Model registry row for '{target}' deleted."}

    def history(self, registry_id):
        obj = self._get(registry_id)
        return build_object_history(obj, {'id': str(obj.id), 'target': obj.target,
                                          'strategy': obj.strategy_code})


class AIAlertRuleUtils(_BaseAIUtils):
    """Company-scoped early-warning rules (manage via ``configure`` perm)."""

    def _get(self, rule_id):
        obj = (AIAlertRule.objects.select_related('company')
               .filter(pk=rule_id, company__in=self.user_companies).first())
        if not obj:
            raise AIAlertRule.DoesNotExist(f"AI alert rule {rule_id} not found.")
        return obj

    def fetch(self):
        qs = AIAlertRule.objects.select_related('company').filter(company__in=self.user_companies)
        params = self.request.query_params
        company_id = params.get('company_id')
        if company_id:
            self._require_company(company_id)
            qs = qs.filter(company__id=company_id)
        target = params.get('target')
        if target:
            qs = qs.filter(target=target)
        is_active = params.get('is_active')
        if is_active in ('true', 'false'):
            qs = qs.filter(is_active=(is_active == 'true'))
        qs = qs.order_by('company', 'target')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(AIAlertRuleListSerializer(page, many=True).data)

    def get(self, rule_id):
        return AIAlertRuleDetailSerializer(self._get(rule_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._resolve_company(payload.get('company') or payload.get('company_id'))
        serializer = AIAlertRuleWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save(company=company, created_by=self._current_employee())
        self._log('CREATE', obj, operation=f"AI alert rule for '{obj.target}' created",
                  additional_context={'event': 'ai_alert_rule_create', 'target': obj.target})
        return AIAlertRuleDetailSerializer(obj).data

    @transaction.atomic
    def update(self, rule_id, payload):
        obj = self._get(rule_id)
        old = self.audit_logger._get_instance_data(obj)
        serializer = AIAlertRuleWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        obj = serializer.save()
        new = self.audit_logger._get_instance_data(obj)
        self._log('UPDATE', obj, changes=self._changes(old, new),
                  operation=f"AI alert rule '{obj.target}' updated")
        return AIAlertRuleDetailSerializer(obj).data

    @transaction.atomic
    def delete(self, rule_id):
        obj = self._get(rule_id)
        target = obj.target
        self._log('DELETE', obj, operation=f"AI alert rule '{target}' deleted")
        obj.delete()
        return {'message': f"AI alert rule for '{target}' deleted."}

    def history(self, rule_id):
        obj = self._get(rule_id)
        return build_object_history(obj, {'id': str(obj.id), 'target': obj.target})
