from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.system_manager_utils import SystemManager

from ..models import Skill
from ..common import build_object_history, generate_unique_code
from ..serializers.resource_serializer import SkillSerializer
from ..resource_feature.utils import _BaseResourceUtils
from snapshot.serializers import CompanyModelSnapshotListSerializer

import logging
logger = logging.getLogger(__name__)


class SkillUtils(_BaseResourceUtils):
    """Company-scoped skill catalogue (feature slug `resource-skill`)."""

    def _get(self, skill_id):
        obj = SystemManager.validate_user_access(
            Skill, skill_id, self.user_companies, {"company__in": self.user_companies})
        if not obj:
            raise Skill.DoesNotExist(f"Skill {skill_id} not found.")
        return obj
    
    def utils(self):
        try:
            information = {}
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            return information
        except Exception:
            raise

    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = Skill.objects.select_related('company').filter(company__id=company_id)
        search = self.request.query_params.get('search')
        category = self.request.query_params.get('category')
        if search:
            qs = qs.filter(Q(name__icontains=search.strip()) | Q(code__icontains=search.strip()))
        if category:
            qs = qs.filter(category=category)
        qs = qs.order_by('name')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(SkillSerializer(page, many=True).data)

    def detail(self, skill_id):
        return SkillSerializer(self._get(skill_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._company(payload.get('company'))
        if not payload.get('code'):
            payload['code'] = generate_unique_code(Skill, company, 'SKL')
        serializer = SkillSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('CREATE', instance)
        return SkillSerializer(instance).data

    @transaction.atomic
    def update(self, skill_id, payload):
        obj = self._get(skill_id)
        previous = SkillSerializer(obj).data
        serializer = SkillSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, SkillSerializer(instance).data))
        return SkillSerializer(instance).data

    @transaction.atomic
    def delete(self, skill_id):
        obj = self._get(skill_id)
        if obj.resource_skills.exists():
            raise ValidationError("Cannot delete skill: it is assigned to resources.")
        self._log('DELETE', obj)
        obj.delete()
        return "Skill deleted successfully."

    def history(self, skill_id):
        obj = self._get(skill_id)
        return build_object_history(obj, {'skill_id': str(obj.id), 'name': obj.name, 'code': obj.code})
