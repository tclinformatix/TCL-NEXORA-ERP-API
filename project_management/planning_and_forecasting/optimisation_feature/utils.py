from system_manager.utils.metadata_builder import MetadataBuilder
from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from system_manager.utils.system_manager_utils import SystemManager

from ..models import (
    Resource, Skill, ScheduleTask, ResourceSkill, ResourceRecommendation,
)
from ..common import build_object_history
from ..resource_feature.utils import _BaseResourceUtils
from ..allocation_feature.utils import AllocationUtils
from ..serializers.resource_serializer import ResourceRecommendationSerializer
from ..engine_core.optimization.capacity import resolve_rate
from ..engine_core.optimization.recommend import CandidateDTO, recommend_resources
from snapshot.serializers import CompanyModelSnapshotListSerializer

import logging
logger = logging.getLogger(__name__)


def _parse(value, default):
    if not value:
        return default
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValidationError(f"Invalid date '{value}'. Use YYYY-MM-DD.")


class RecommendationUtils(_BaseResourceUtils):
    """Generates and manages resource recommendations (heuristic optimiser)."""

    @property
    def _allocation(self):
        return AllocationUtils(self.request)
    
    def utils(self):
        """MetadataBuilder contract: ``?static=true`` / ``?schedule_task=true`` (``company_id``)."""
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('status', ResourceRecommendation.STATUS_CHOICES)
            builder.add_companies(self.user_companies)
        if builder.wants('schedule_task'):
            # The task's own name, not its schedule's title. A "Task"
            # picker built from `schedule__title` labelled every task in a
            # schedule identically -- thirteen tasks came back reading
            # "Baseline Programme", "Baseline Programme", ... with nothing
            # to tell them apart. The schedule stays alongside as context.
            builder.add_page('schedule_task',
                             ScheduleTask.objects.filter(
                                 schedule__project__project_type__company__id=builder.require_company())
                             .select_related('schedule').order_by('schedule__title', 'wbs_code'),
                             lambda tasks: [{
                                 'id': t.id,
                                 'task_name': t.task_name,
                                 'schedule__title': t.schedule.title if t.schedule_id else None,
                                 'label': (f"{t.task_name} — {t.schedule.title}"
                                           if t.schedule_id and t.schedule.title else t.task_name),
                             } for t in tasks],
                             ['task_name', 'schedule__title', 'wbs_code'])
        return builder.build()

    def _get(self, rec_id):
        rec = (ResourceRecommendation.objects
               .select_related('recommended_resource', 'task', 'required_skill')
               .filter(pk=rec_id).first())
        if not rec:
            raise ResourceRecommendation.DoesNotExist(f"Recommendation {rec_id} not found.")
        SystemManager._check_user_company_permission(self.user_companies, rec.recommended_resource.company_id)
        return rec

    # ---------------- generate ----------------
    @transaction.atomic
    def generate(self, payload):
        company_id = payload.get('company') or self.request.query_params.get('company_id')
        self._require_company(company_id)

        task = None
        task_id = payload.get('task')
        if task_id:
            task = ScheduleTask.objects.filter(pk=task_id).first()
            if not task:
                raise ValidationError("Task not found.")

        skill = None
        skill_id = payload.get('required_skill')
        if skill_id:
            skill = Skill.objects.filter(pk=skill_id, company__id=company_id).first()
            if not skill:
                raise ValidationError("Skill not found for this company.")

        start = _parse(payload.get('from'), task.planned_start if task else date.today())
        end = _parse(payload.get('to'), task.planned_end if task else start + timedelta(days=13))
        if end < start:
            raise ValidationError("'to' cannot be before 'from'.")
        required_hours = Decimal(str(payload.get('required_hours') or 0))
        target_location = payload.get('location')
        rec_type = payload.get('recommendation_type', 'assign')
        limit = int(payload.get('limit') or 10)

        resources = Resource.objects.filter(company__id=company_id, status='active')
        if payload.get('resource_type'):
            resources = resources.filter(resource_type=payload['resource_type'])
        skill_scores = {}
        if skill:
            rows = ResourceSkill.objects.filter(skill=skill, resource__in=resources)
            skill_scores = {r.resource_id: Decimal(r.proficiency_score) / 5 for r in rows}
            resources = resources.filter(id__in=skill_scores.keys())

        alloc = self._allocation
        candidates = []
        for r in resources:
            amap = alloc._availability_map(r, start, end)
            dmap = alloc._demand_map(r, start, end, only_hard=True)
            avail = sum((Decimal(v[0]) for v in amap.values()), Decimal('0'))
            demand = sum((Decimal(v) for v in dmap.values()), Decimal('0'))
            free = avail - demand
            rate = resolve_rate(list(r.rates.all()), start, 'standard')
            candidates.append(CandidateDTO(
                resource_id=str(r.id), name=r.name,
                free_hours=free if free > 0 else Decimal('0'),
                required_hours=required_hours,
                skill_score=skill_scores.get(r.id, Decimal('1')),
                cost_rate=Decimal(rate.hourly_rate) if rate else Decimal('0'),
                same_location=bool(target_location and r.home_location_ref == target_location)))

        ranked = recommend_resources(candidates)[:limit]

        # Replace prior open suggestions for this task/skill scope.
        prior = ResourceRecommendation.objects.filter(status='suggested', recommendation_type=rec_type)
        if task:
            prior = prior.filter(task=task)
        else:
            prior = prior.filter(task__isnull=True, required_skill=skill)
        prior.delete()

        created = []
        for dto in ranked:
            rec = ResourceRecommendation.objects.create(
                task=task, required_skill=skill,
                recommended_resource_id=dto.resource_id, score=dto.score,
                rationale=dto.rationale, recommendation_type=rec_type,
                status='suggested', generated_by='heuristic')
            created.append(rec)

        self._log('GENERATE', created[0] if created else None,
                  operation="Resource recommendations generated",
                  additional_context={'event': 'recommendations_generated',
                                      'count': len(created), 'task': str(task.id) if task else None}) \
            if created else None
        return ResourceRecommendationSerializer(created, many=True).data

    # ---------------- read ----------------
    def fetch(self):
        task_id = self.request.query_params.get('task')
        company_id = self.request.query_params.get('company_id')
        qs = ResourceRecommendation.objects.select_related('recommended_resource', 'task', 'required_skill')
        if task_id:
            qs = qs.filter(task_id=task_id)
        elif company_id:
            self._require_company(company_id)
            qs = qs.filter(recommended_resource__company__id=company_id)
        else:
            raise ValidationError("Provide task or company_id.")
        status_filter = self.request.query_params.get('status')
        if status_filter:
            qs = qs.filter(status=status_filter)
        return ResourceRecommendationSerializer(qs.order_by('-score'), many=True).data

    # ---------------- accept / dismiss ----------------
    @transaction.atomic
    def accept(self, rec_id, payload=None):
        payload = payload or {}
        rec = self._get(rec_id)
        if not rec.task_id:
            raise ValidationError("Recommendation has no task to assign to.")
        assignment = self._allocation.create({
            'task': str(rec.task_id),
            'resource': str(rec.recommended_resource_id),
            'allocation_percentage': payload.get('allocation_percentage', '100.00'),
            'assigned_from': payload.get('assigned_from') or (rec.task.planned_start.isoformat() if rec.task.planned_start else None),
            'assigned_to': payload.get('assigned_to') or (rec.task.planned_end.isoformat() if rec.task.planned_end else None),
            'booking_type': 'soft',
        })
        rec.status = 'accepted'
        rec.save(update_fields=['status', 'updated_at'])
        self._log('UPDATE', rec.recommended_resource, operation="Recommendation accepted",
                  additional_context={'event': 'recommendation_accepted', 'recommendation': str(rec.id)})
        return {'recommendation': ResourceRecommendationSerializer(rec).data, 'assignment': assignment}

    @transaction.atomic
    def dismiss(self, rec_id):
        rec = self._get(rec_id)
        rec.status = 'dismissed'
        rec.save(update_fields=['status', 'updated_at'])
        self._log('UPDATE', rec.recommended_resource, operation="Recommendation dismissed",
                  additional_context={'event': 'recommendation_dismissed', 'recommendation': str(rec.id)})
        return ResourceRecommendationSerializer(rec).data

    def history(self, rec_id):
        rec = self._get(rec_id)
        return build_object_history(rec, {'recommendation_id': str(rec.id),
                                          'resource': rec.recommended_resource.name, 'status': rec.status})
