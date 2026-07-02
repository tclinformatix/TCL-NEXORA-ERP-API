from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from audit.mixins import AuditLogMixin
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot, LocationModelSnapshot
from snapshot.serializers import CompanyModelSnapshotListSerializer
from ..models import Resource, Team, TeamMember, Skill, ResourceSkill, ResourceRate,ResourceShift,ResourceAvailability
from ..common import build_object_history, generate_unique_code
from ..serializers.resource_serializer import (
    ResourceListSerializer, ResourceDetailSerializer, ResourceWriteSerializer,
    TeamListSerializer, TeamDetailSerializer, TeamWriteSerializer, TeamMemberSerializer,
    ResourceSkillSerializer, ResourceRateSerializer,
)
from inventory_management.models import UnitOfMeasure
from ..models.calendar import Calendar

import logging
logger = logging.getLogger(__name__)


class _BaseResourceUtils:
    """Shared request/company plumbing for resource-planning utilities."""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company, self.user_companies = self.user_access_service_utils.get_user_company()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def _require_company(self, company_id):
        if not company_id:
            raise ValidationError("Company ID is required")
        SystemManager._check_user_company_permission(self.user_companies, company_id)

    def _company(self, company_id):
        self._require_company(company_id)
        try:
            return CompanyModelSnapShot.objects.get(id=company_id)
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Company not found.")

    def _log(self, action, instance, **kwargs):
        self.audit_logger.log_action(request=self.request, action=action, instance=instance, **kwargs)

    def _changes(self, old, new):
        return self.audit_logger._get_changes(old_data=old, new_data=new)


# ===================== Resource master =====================
class ResourceUtils(_BaseResourceUtils):

    def _get(self, resource_id):
        obj = SystemManager.validate_user_access(
            Resource, resource_id, self.user_companies, {"company__in": self.user_companies})
        if not obj:
            raise Resource.DoesNotExist(f"Resource {resource_id} not found.")
        return obj
    
    def resource_skill_utils(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')
            information['proficiency_choice'] = dict(ResourceSkill.PROFICIENCY_CHOICES)
            information['proficiency_score_map'] = ResourceSkill.PROFICIENCY_SCORE_MAP
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                information['resource'] = list(Resource.objects.filter(company__id=company_id)
                                               .values('id','code','name'))
                information['skill'] = list(Skill.objects.filter(company__id=company_id)
                                            .values('id','code','name'))
            return information
        except Exception:
            raise

    def resource_rates_utils(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')
            information['resource_rate'] = dict(ResourceRate.RATE_TYPE_CHOICES)
            information['cost_basis_choice'] = dict(ResourceRate.COST_BASIS_CHOICES)
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                information['resource'] = list(Resource.objects.filter(company__id=company_id)
                                               .values('id','code','name'))
            return information
        except Exception:
            raise

    def resource_availability_utils(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')
            information['reason_choice'] = dict(ResourceAvailability.REASON_CHOICES)
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                information['resource'] = list(Resource.objects.filter(company__id=company_id)
                                               .values('id','code','name'))
            return information
        except Exception:
            raise
    
    def utility_information(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')
            information['resource_type'] = dict(Resource.RESOURCE_TYPE_CHOICES)
            information['resource_reference_source'] = dict(Resource.REFERENCE_SOURCE_CHOICES)
            information['status'] = dict(Resource.STATUS_CHOICES)
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                company = CompanyModelSnapShot.objects.get(id=company_id)
                information['locations'] = list(LocationModelSnapshot.objects.filter(company_reference_id=company.reference_id)
                                                .values('id','location_name'))
                information['employees'] = list(EmployeeModelSnapshot.objects.filter(company_reference_id=company.reference_id)
                                                .values('employee_id','employee_full_name'))
                information['department'] = list(EmployeeModelSnapshot.objects.filter(company_reference_id=company.reference_id)
                                                .values('employee_department_id','employee_department_name').distinct())
                information['uom'] = list(UnitOfMeasure.objects.filter(company__id=company_id)
                                          .values('id','name','symbol'))
                information['calendar'] = list(Calendar.objects.filter(company__id=company_id)
                                               .values('id','name'))
                information['resource_shift'] = list(ResourceShift.objects.filter(resource__company__id=company_id)
                                                     .values('id','resource__name','shift__calendar__name'))
            return information
        except Exception:
            raise

    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = Resource.objects.select_related('company', 'employee', 'default_calendar').filter(company__id=company_id)
        search = self.request.query_params.get('search')
        resource_type = self.request.query_params.get('resource_type')
        status = self.request.query_params.get('status')
        department = self.request.query_params.get('department')
        if search:
            qs = qs.filter(Q(name__icontains=search.strip()) | Q(code__icontains=search.strip()))
        if resource_type and resource_type != 'All':
            qs = qs.filter(resource_type=resource_type)
        if status and status != 'All':
            qs = qs.filter(status=status)
        if department:
            qs = qs.filter(department_ref=department)
        qs = qs.order_by('name')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(ResourceListSerializer(page, many=True).data)

    def detail(self, resource_id):
        return ResourceDetailSerializer(self._get(resource_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._company(payload.get('company'))
        if not payload.get('code'):
            payload['code'] = generate_unique_code(Resource, company, 'RES')
        serializer = ResourceWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('CREATE', instance)
        return ResourceDetailSerializer(instance).data

    @transaction.atomic
    def update(self, resource_id, payload):
        obj = self._get(resource_id)
        previous = ResourceDetailSerializer(obj).data
        serializer = ResourceWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, ResourceDetailSerializer(instance).data))
        return ResourceDetailSerializer(instance).data

    @transaction.atomic
    def delete(self, resource_id):
        obj = self._get(resource_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Resource deleted successfully."

    @transaction.atomic
    def register_from_source(self, payload):
        """
        Auto-register a Resource as a thin pointer to its system of record.
        payload: {company, resource_type, reference_source, reference_id, [name], [code]}
        """
        company = self._company(payload.get('company'))
        reference_source = payload.get('reference_source')
        reference_id = payload.get('reference_id')
        resource_type = payload.get('resource_type')
        if not (reference_source and reference_id and resource_type):
            raise ValidationError("resource_type, reference_source and reference_id are required.")

        # De-duplicate: same source pointer within the company.
        existing = Resource.objects.filter(
            company=company, reference_source=reference_source, reference_id=str(reference_id)).first()
        if existing:
            raise ValidationError("A resource already exists for this source reference.")

        data = {
            'company': company.id,
            'resource_type': resource_type,
            'reference_source': reference_source,
            'reference_id': str(reference_id),
            'name': payload.get('name'),
        }
        data.update(self._resolve_source(reference_source, reference_id, company))
        # Caller-supplied name wins if explicitly provided.
        if payload.get('name'):
            data['name'] = payload['name']
        if not data.get('name'):
            raise ValidationError("Could not resolve a name from the source; provide 'name' explicitly.")
        data['code'] = payload.get('code') or generate_unique_code(Resource, company, 'RES')

        serializer = ResourceWriteSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('CREATE', instance, operation=f"Registered from {reference_source}",
                  additional_context={'event': 'register_from_source', 'reference_source': reference_source,
                                      'reference_id': str(reference_id)})
        return ResourceDetailSerializer(instance).data

    def _resolve_source(self, reference_source, reference_id, company):
        """Best-effort enrichment of the new Resource from its source system."""
        out = {}
        if reference_source == 'snapshot_employee':
            emp = EmployeeModelSnapshot.objects.filter(pk=reference_id).first()
            if not emp:
                raise ValidationError(f"Employee snapshot {reference_id} not found.")
            out['employee'] = emp.pk
            out['name'] = emp.employee_full_name
            out['department_ref'] = emp.employee_department_id
            out['home_location_ref'] = emp.working_location_id
        elif reference_source == 'asset_mgmt':
            from asset_management.models import Asset
            asset = Asset.objects.filter(pk=reference_id, company=company).first()
            if not asset:
                raise ValidationError(f"Asset {reference_id} not found for this company.")
            out['name'] = asset.name
        elif reference_source == 'inventory':
            from inventory_management.models import Item
            item = Item.objects.filter(pk=reference_id, company=company).first()
            if not item:
                raise ValidationError(f"Item {reference_id} not found for this company.")
            out['name'] = item.name
            out['unit_of_measure'] = item.base_uom_id
            out['is_consumable'] = item.is_consumable
        elif reference_source == 'supplier_mgmt':
            from supplier_management.models import Supplier
            supplier = Supplier.objects.filter(pk=reference_id, company=company).first()
            if not supplier:
                raise ValidationError(f"Supplier {reference_id} not found for this company.")
            out['name'] = supplier.supplier_name
        return out

    def history(self, resource_id):
        obj = self._get(resource_id)
        return build_object_history(obj, {
            'resource_id': str(obj.id), 'name': obj.name, 'code': obj.code,
            'resource_type': obj.resource_type, 'status': obj.status,
        })

    # ---------------- skill matrix (per resource) ----------------
    def fetch_skills(self, resource_id):
        resource = self._get(resource_id)
        rows = resource.skills.select_related('skill').order_by('skill__name')
        return ResourceSkillSerializer(rows, many=True).data

    @transaction.atomic
    def add_skill(self, resource_id, payload):
        resource = self._get(resource_id)
        skill_id = payload.get('skill')
        if not skill_id:
            raise ValidationError("skill is required.")
        skill = Skill.objects.filter(pk=skill_id, company=resource.company).first()
        if not skill:
            raise ValidationError("Skill not found for this company.")
        data = dict(payload)
        data['resource'] = resource.id
        data['skill'] = skill.id
        proficiency = data.get('proficiency', 'intermediate')
        instance, created = ResourceSkill.objects.update_or_create(
            resource=resource, skill=skill,
            defaults={
                'proficiency': proficiency,
                'proficiency_score': ResourceSkill.PROFICIENCY_SCORE_MAP.get(proficiency, 2),
                'certified': data.get('certified', False),
                'certified_until': data.get('certified_until'),
                'source': data.get('source', 'manual'),
            },
        )
        self._log('CREATE' if created else 'UPDATE', instance,
                  operation=f"Skill {'added' if created else 'updated'}: {skill.name}")
        return ResourceSkillSerializer(instance).data

    @transaction.atomic
    def update_skill(self, resource_id, resource_skill_id, payload):
        resource = self._get(resource_id)
        rs = ResourceSkill.objects.filter(pk=resource_skill_id, resource=resource).first()
        if not rs:
            raise ValidationError("Resource skill not found.")
        previous = ResourceSkillSerializer(rs).data
        serializer = ResourceSkillSerializer(rs, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        if 'proficiency' in payload:
            instance.proficiency_score = ResourceSkill.PROFICIENCY_SCORE_MAP.get(
                instance.proficiency, instance.proficiency_score)
            instance.save(update_fields=['proficiency_score'])
        self._log('UPDATE', instance, changes=self._changes(previous, ResourceSkillSerializer(instance).data))
        return ResourceSkillSerializer(instance).data

    @transaction.atomic
    def remove_skill(self, resource_id, resource_skill_id):
        resource = self._get(resource_id)
        rs = ResourceSkill.objects.filter(pk=resource_skill_id, resource=resource).first()
        if not rs:
            raise ValidationError("Resource skill not found.")
        self._log('DELETE', rs, operation="Skill removed")
        rs.delete()
        return "Skill removed successfully."

    def skill_matrix(self):
        """Grid of resources × skills for a company (optionally a department)."""
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        department = self.request.query_params.get('department')
        resources = Resource.objects.filter(company__id=company_id)
        if department:
            resources = resources.filter(department_ref=department)
        resources = resources.order_by('name')
        rows = []
        for r in resources:
            skills = ResourceSkillSerializer(
                r.skills.select_related('skill').all(), many=True).data
            rows.append({'resource_id': str(r.id), 'resource_name': r.name,
                         'resource_type': r.resource_type, 'department_ref': r.department_ref,
                         'skills': skills})
        return {'company_id': str(company_id), 'count': len(rows), 'matrix': rows}

    # ---------------- rates (per resource) ----------------
    def fetch_rates(self, resource_id):
        resource = self._get(resource_id)
        rows = resource.rates.order_by('rate_type', '-effective_from')
        return ResourceRateSerializer(rows, many=True).data

    @transaction.atomic
    def add_rate(self, resource_id, payload):
        resource = self._get(resource_id)
        data = dict(payload)
        data['resource'] = resource.id
        serializer = ResourceRateSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('CREATE', instance, operation=f"Rate added: {instance.rate_type}")
        return ResourceRateSerializer(instance).data

    @transaction.atomic
    def update_rate(self, resource_id, rate_id, payload):
        resource = self._get(resource_id)
        rate = ResourceRate.objects.filter(pk=rate_id, resource=resource).first()
        if not rate:
            raise ValidationError("Rate not found.")
        previous = ResourceRateSerializer(rate).data
        serializer = ResourceRateSerializer(rate, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, ResourceRateSerializer(instance).data))
        return ResourceRateSerializer(instance).data

    @transaction.atomic
    def delete_rate(self, resource_id, rate_id):
        resource = self._get(resource_id)
        rate = ResourceRate.objects.filter(pk=rate_id, resource=resource).first()
        if not rate:
            raise ValidationError("Rate not found.")
        self._log('DELETE', rate, operation="Rate removed")
        rate.delete()
        return "Rate removed successfully."


# ===================== Team =====================
class TeamUtils(_BaseResourceUtils):

    def _get(self, team_id):
        obj = SystemManager.validate_user_access(
            Team, team_id, self.user_companies, {"company__in": self.user_companies})
        if not obj:
            raise Team.DoesNotExist(f"Team {team_id} not found.")
        return obj
    
    def utility_information(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                company = CompanyModelSnapShot.objects.get(id=company_id)
                information['employees'] = list(EmployeeModelSnapshot.objects.filter(company_reference_id=company.reference_id)
                                                .values('employee_id','employee_full_name'))
                information['department'] = list(EmployeeModelSnapshot.objects.filter(company_reference_id=company.reference_id)
                                                .values('employee_department_id','employee_department_name').distinct())
                information['resource'] = list(Resource.objects.filter(company__id=company_id)
                                               .values('id','code','name'))
            return information
        except Exception:
            raise

    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = Team.objects.select_related('company', 'lead').filter(company__id=company_id)
        search = self.request.query_params.get('search')
        if search:
            qs = qs.filter(Q(name__icontains=search.strip()) | Q(code__icontains=search.strip()))
        qs = qs.order_by('name')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(TeamListSerializer(page, many=True).data)

    def detail(self, team_id):
        return TeamDetailSerializer(self._get(team_id)).data

    @transaction.atomic
    def create(self, payload):
        company = self._company(payload.get('company'))
        if not payload.get('code'):
            payload['code'] = generate_unique_code(Team, company, 'TEAM')
        serializer = TeamWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('CREATE', instance)
        return TeamDetailSerializer(instance).data

    @transaction.atomic
    def update(self, team_id, payload):
        obj = self._get(team_id)
        previous = TeamDetailSerializer(obj).data
        serializer = TeamWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, TeamDetailSerializer(instance).data))
        return TeamDetailSerializer(instance).data

    @transaction.atomic
    def delete(self, team_id):
        obj = self._get(team_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Team deleted successfully."

    @transaction.atomic
    def add_member(self, team_id, payload):
        team = self._get(team_id)
        resource_id = payload.get('resource')
        if not resource_id:
            raise ValidationError("resource is required.")
        resource = Resource.objects.filter(pk=resource_id, company=team.company).first()
        if not resource:
            raise ValidationError("Resource not found for this company.")
        if TeamMember.objects.filter(team=team, resource=resource).exists():
            raise ValidationError("Resource is already a member of this team.")
        data = dict(payload)
        data['team'] = team.id
        serializer = TeamMemberSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', team, operation=f"Member added: {resource.name}",
                  additional_context={'event': 'team_member_added'})
        return TeamMemberSerializer(instance).data

    @transaction.atomic
    def remove_member(self, team_id, member_id):
        team = self._get(team_id)
        member = TeamMember.objects.filter(pk=member_id, team=team).first()
        if not member:
            raise ValidationError("Team member not found.")
        member.delete()
        self._log('UPDATE', team, operation="Member removed",
                  additional_context={'event': 'team_member_removed'})
        return "Member removed successfully."

    def history(self, team_id):
        obj = self._get(team_id)
        return build_object_history(obj, {'team_id': str(obj.id), 'name': obj.name, 'code': obj.code})
