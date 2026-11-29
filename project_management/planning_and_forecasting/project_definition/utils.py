from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from audit.mixins import AuditLogMixin
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager

from project_management.models import Project
from ..models import (
    Portfolio, Program, ProgramProject, BusinessUnit, ProjectCategory,
    StrategicGoal, ProjectStrategicAlignment, ProjectPlanningProfile,
    PlanningTemplate, PlanningTemplateItem,
)
from ..common import build_object_history, generate_unique_code
from ..serializers.definition_serializer import (
    PortfolioListSerializer, PortfolioDetailSerializer, PortfolioWriteSerializer,
    ProgramListSerializer, ProgramDetailSerializer, ProgramWriteSerializer, ProgramProjectSerializer,
    BusinessUnitSerializer, ProjectCategorySerializer, StrategicGoalSerializer,
    ProjectPlanningProfileSerializer, ProjectStrategicAlignmentSerializer,
    PlanningTemplateListSerializer, PlanningTemplateDetailSerializer,
    PlanningTemplateWriteSerializer, PlanningTemplateItemSerializer,
)
from snapshot.serializers import CompanyModelSnapshotListSerializer
from project_management.serializers.project_serializers import ProjectListSerializer
from system_manager.utils.metadata_builder import MetadataBuilder

import logging
logger = logging.getLogger(__name__)


class _BasePlanningUtils:
    """Shared request/company plumbing for definition utilities."""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company, self.user_companies = self.user_access_service_utils.get_user_company()
        self.location,self.locations = self.user_access_service_utils.get_user_location()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def _require_company(self, company_id):
        if not company_id:
            raise ValidationError("Company ID is required")
        SystemManager._check_user_company_permission(self.user_companies, company_id)

    def _log(self, action, instance, **kwargs):
        self.audit_logger.log_action(request=self.request, action=action, instance=instance, **kwargs)

    def _changes(self, old, new):
        return self.audit_logger._get_changes(old_data=old, new_data=new)


# ===================== Portfolio =====================
class PortfolioUtils(_BasePlanningUtils):

    def _get(self, portfolio_id):
        obj = SystemManager.validate_user_access(Portfolio, portfolio_id, self.user_companies, {"company__in": self.user_companies})
        if not obj:
            raise Portfolio.DoesNotExist(f"Portfolio {portfolio_id} not found.")
        return obj
    
    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        employee = self.request.query_params.get("employee","false")

        if static == "true":
            builder.add_choices("status",Portfolio.STATUS_CHOICES)
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if employee == "true":
            builder.add_employees()

        return builder.build()

    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = Portfolio.objects.select_related('company', 'owner').filter(company__id=company_id)
        search = self.request.query_params.get('search')
        status = self.request.query_params.get('status')
        if search:
            qs = qs.filter(Q(name__icontains=search.strip()) | Q(code__icontains=search.strip()))
        if status and status != 'All':
            qs = qs.filter(status=status)
        qs = qs.order_by('name')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(PortfolioListSerializer(page, many=True).data)

    def detail(self, portfolio_id):
        return PortfolioDetailSerializer(self._get(portfolio_id)).data

    @transaction.atomic
    def create(self, payload):
        company_id = payload.get('company')
        self._require_company(company_id)
        if not payload.get('code'):
            from snapshot.models import CompanyModelSnapShot
            company = CompanyModelSnapShot.objects.get(id=company_id)
            payload['code'] = generate_unique_code(Portfolio, company, 'PF')
        serializer = PortfolioWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('CREATE', instance)
        return PortfolioDetailSerializer(instance).data

    @transaction.atomic
    def update(self, portfolio_id, payload):
        obj = self._get(portfolio_id)
        if obj.status == 'archived':
            raise ValidationError("Cannot edit an archived portfolio.")
        previous = PortfolioDetailSerializer(obj).data
        serializer = PortfolioWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, PortfolioDetailSerializer(instance).data))
        return PortfolioDetailSerializer(instance).data

    @transaction.atomic
    def delete(self, portfolio_id):
        obj = self._get(portfolio_id)
        if obj.programs.exists():
            raise ValidationError("Cannot delete portfolio: it has programs. Reassign or remove them first.")
        self._log('DELETE', obj)
        obj.delete()
        return "Portfolio deleted successfully."

    def get_health(self, portfolio_id):
        obj = self._get(portfolio_id)
        programs = obj.programs.all()
        project_links = ProgramProject.objects.filter(program__portfolio=obj).select_related(
            'project__planning_profile'
        )
        rag = {'green': 0, 'amber': 0, 'red': 0, 'unknown': 0}
        for link in project_links:
            profile = getattr(link.project, 'planning_profile', None)
            rag[profile.health if profile else 'unknown'] += 1
        composite = 'green'
        if rag['red'] > 0:
            composite = 'red'
        elif rag['amber'] > 0:
            composite = 'amber'
        elif rag['green'] == 0:
            composite = 'unknown'
        return {
            'portfolio_id': str(obj.id), 'portfolio_name': obj.name, 'status': obj.status,
            'program_count': programs.count(), 'project_count': project_links.count(),
            'rag_breakdown': rag, 'composite_health': composite,
        }

    def history(self, portfolio_id):
        obj = self._get(portfolio_id)
        return build_object_history(obj, {'portfolio_id': str(obj.id), 'name': obj.name, 'code': obj.code, 'status': obj.status})


# ===================== Program =====================
class ProgramUtils(_BasePlanningUtils):

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        portfolio = self.request.query_params.get("portfolio","false")
        employee = self.request.query_params.get("employee","false")
        project = self.request.query_params.get("project","false")

        if static == "true":
            builder.add_choices("status",Program.STATUS_CHOICES)
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if portfolio == "true":
            builder.add_portfolios()
        if employee == "true":
            builder.add_employees()
        if project == "true":
            builder.add_projects()

        return builder.build()

    def _get(self, program_id):
        obj = SystemManager.validate_user_access(Program, program_id, self.user_companies, {"company__in": self.user_companies})
        if not obj:
            raise Program.DoesNotExist(f"Program {program_id} not found.")
        return obj

    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = Program.objects.select_related('company', 'manager', 'portfolio').filter(company__id=company_id)
        search = self.request.query_params.get('search')
        status = self.request.query_params.get('status')
        portfolio = self.request.query_params.get('portfolio')
        if search:
            qs = qs.filter(Q(name__icontains=search.strip()) | Q(code__icontains=search.strip()))
        if status and status != 'All':
            qs = qs.filter(status=status)
        if portfolio:
            qs = qs.filter(portfolio__id=portfolio)
        qs = qs.order_by('name')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(ProgramListSerializer(page, many=True).data)

    def detail(self, program_id):
        return ProgramDetailSerializer(self._get(program_id)).data

    @transaction.atomic
    def create(self, payload):
        company_id = payload.get('company')
        self._require_company(company_id)
        if not payload.get('code'):
            from snapshot.models import CompanyModelSnapShot
            company = CompanyModelSnapShot.objects.get(id=company_id)
            payload['code'] = generate_unique_code(Program, company, 'PRG')
        payload['created_by'] = self.request.user.username
        serializer = ProgramWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('CREATE', instance)
        return ProgramDetailSerializer(instance).data

    @transaction.atomic
    def update(self, program_id, payload):
        obj = self._get(program_id)
        if obj.status == 'archived':
            raise ValidationError("Cannot edit an archived program.")
        previous = ProgramDetailSerializer(obj).data
        serializer = ProgramWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, ProgramDetailSerializer(instance).data))
        return ProgramDetailSerializer(instance).data

    @transaction.atomic
    def delete(self, program_id):
        obj = self._get(program_id)
        if obj.program_projects.exists():
            raise ValidationError("Cannot delete program: it has linked projects. Detach them first.")
        self._log('DELETE', obj)
        obj.delete()
        return "Program deleted successfully."

    @transaction.atomic
    def attach_project(self, program_id, project_code, sort_order=0):
        program = self._get(program_id)
        try:
            project = Project.objects.get(project_code=project_code)
        except Project.DoesNotExist:
            raise ValidationError(f"Project {project_code} not found.")
        # Business rule: a project may belong to at most one program.
        existing = ProgramProject.objects.filter(project=project).exclude(program=program)
        if existing.exists():
            raise ValidationError("Project is already linked to another program.")
        link, created = ProgramProject.objects.get_or_create(
            program=program, project=project, defaults={'sort_order': sort_order}
        )
        if not created:
            raise ValidationError("Project is already attached to this program.")
        self._log('UPDATE', program, operation=f"Attached project {project_code}",
                  additional_context={'event': 'attach_project', 'project_code': project_code})
        return ProgramProjectSerializer(link).data

    @transaction.atomic
    def detach_project(self, program_id, project_code):
        program = self._get(program_id)
        try:
            link = ProgramProject.objects.get(program=program, project__project_code=project_code)
        except ProgramProject.DoesNotExist:
            raise ValidationError("Project is not attached to this program.")
        link.delete()
        self._log('UPDATE', program, operation=f"Detached project {project_code}",
                  additional_context={'event': 'detach_project', 'project_code': project_code})
        return "Project detached successfully."

    def history(self, program_id):
        obj = self._get(program_id)
        return build_object_history(obj, {'program_id': str(obj.id), 'name': obj.name, 'code': obj.code, 'status': obj.status})


# ===================== Generic reference data =====================
class _ReferenceDataUtils(_BasePlanningUtils):
    model = None
    serializer = None
    code_prefix = None
    label = "record"

    def _get(self, pk):
        obj = SystemManager.validate_user_access(self.model, pk, self.user_companies, {"company__in": self.user_companies})
        if not obj:
            raise self.model.DoesNotExist(f"{self.label} {pk} not found.")
        return obj

    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = self.model.objects.filter(company__id=company_id)
        search = self.request.query_params.get('search')
        if search and hasattr(self.model, 'name'):
            qs = qs.filter(Q(name__icontains=search.strip()))
        elif search and self.model is StrategicGoal:
            qs = qs.filter(Q(title__icontains=search.strip()))
        qs = qs.order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(self.serializer(page, many=True).data)

    def detail(self, pk):
        return self.serializer(self._get(pk)).data

    @transaction.atomic
    def create(self, payload):
        company_id = payload.get('company')
        self._require_company(company_id)
        if self.code_prefix and not payload.get('code'):
            from snapshot.models import CompanyModelSnapShot
            company = CompanyModelSnapShot.objects.get(id=company_id)
            payload['code'] = generate_unique_code(self.model, company, self.code_prefix)
        serializer = self.serializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('CREATE', instance)
        return self.serializer(instance).data

    @transaction.atomic
    def update(self, pk, payload):
        obj = self._get(pk)
        previous = self.serializer(obj).data
        serializer = self.serializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, self.serializer(instance).data))
        return self.serializer(instance).data

    @transaction.atomic
    def delete(self, pk):
        obj = self._get(pk)
        self._log('DELETE', obj)
        obj.delete()
        return f"{self.label} deleted successfully."


class BusinessUnitUtils(_ReferenceDataUtils):
    model = BusinessUnit
    serializer = BusinessUnitSerializer
    code_prefix = 'BU'
    label = "Business unit"

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static", "false")
        employee = self.request.query_params.get("employee", "false")

        if static == "true":
            builder.add_serializer("companies", self.user_companies, CompanyModelSnapshotListSerializer)

        if employee == "true":
            builder.add_employees()

        return builder.build()

    def history(self, pk):
        obj = self._get(pk)
        return build_object_history(obj, {'business_unit_id': str(obj.id), 'name': obj.name, 'code': obj.code, 'is_active': obj.is_active})


class ProjectCategoryUtils(_ReferenceDataUtils):
    model = ProjectCategory
    serializer = ProjectCategorySerializer
    code_prefix = 'CAT'
    label = "Project category"

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static", "false")
        project_category = self.request.query_params.get("project_category","false")

        if static == "true":
            builder.add_serializer("companies", self.user_companies, CompanyModelSnapshotListSerializer)
        if project_category == "true":
            builder.add_project_categories()

        return builder.build()

    def history(self, pk):
        obj = self._get(pk)
        return build_object_history(obj, {'category_id': str(obj.id), 'name': obj.name, 'code': obj.code, 'is_active': obj.is_active})


class StrategicGoalUtils(_ReferenceDataUtils):
    model = StrategicGoal
    serializer = StrategicGoalSerializer
    code_prefix = None
    label = "Strategic goal"

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static", "false")
        portfolio = self.request.query_params.get("portfolio", "false")
        if static == "true":
            builder.add_choices("status", StrategicGoal.STATUS_CHOICES)
            builder.add_serializer("companies",self.user_companies,CompanyModelSnapshotListSerializer)
        if portfolio == "true":
            builder.add_portfolios()

        return builder.build()

    def history(self, pk):
        obj = self._get(pk)
        return build_object_history(obj, {'goal_id': str(obj.id), 'title': obj.title, 'status': obj.status})


# ===================== Planning profile & goal alignment =====================
class PlanningTemplateUtils(_BasePlanningUtils):
    """Authoring of reusable WBS/schedule templates and their items."""

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static", "false")
        category = self.request.query_params.get("category", "false")
        planning_template = self.request.query_params.get("planning_template","false")
        planning_template_item = self.request.query_params.get("plannig_template_item","false")

        if static == "true":
            builder.add_choices("template_type", PlanningTemplate.TEMPLATE_TYPE_CHOICES)
            builder.add_choices("item_type", PlanningTemplateItem.ITEM_TYPE_CHOICES)
            builder.add_serializer("companies", self.user_companies, CompanyModelSnapshotListSerializer)
        if category == "true":
            builder.add_project_categories()
        if planning_template == "true":
            builder.add_planning_template()
        if planning_template_item == "true":
            builder.add_planning_template_item()

        return builder.build()

    def _get(self, template_id):
        obj = SystemManager.validate_user_access(PlanningTemplate, template_id, self.user_companies, {"company__in": self.user_companies})
        if not obj:
            raise PlanningTemplate.DoesNotExist(f"Planning template {template_id} not found.")
        return obj

    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        self._require_company(company_id)
        qs = PlanningTemplate.objects.filter(company__id=company_id)
        template_type = self.request.query_params.get('template_type')
        search = self.request.query_params.get('search')
        if template_type:
            qs = qs.filter(template_type=template_type)
        if search:
            qs = qs.filter(Q(name__icontains=search.strip()))
        qs = qs.order_by('name')
        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        return paginator.get_paginated_response(PlanningTemplateListSerializer(page, many=True).data)

    def detail(self, template_id):
        return PlanningTemplateDetailSerializer(self._get(template_id)).data

    @transaction.atomic
    def create(self, payload):
        company_id = payload.get('company')
        self._require_company(company_id)
        payload['created_by'] = self.request.user.username
        serializer = PlanningTemplateWriteSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('CREATE', instance)
        return PlanningTemplateDetailSerializer(instance).data

    @transaction.atomic
    def update(self, template_id, payload):
        obj = self._get(template_id)
        previous = PlanningTemplateDetailSerializer(obj).data
        serializer = PlanningTemplateWriteSerializer(obj, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', instance, changes=self._changes(previous, PlanningTemplateDetailSerializer(instance).data))
        return PlanningTemplateDetailSerializer(instance).data

    @transaction.atomic
    def delete(self, template_id):
        obj = self._get(template_id)
        self._log('DELETE', obj)
        obj.delete()
        return "Planning template deleted successfully."

    @transaction.atomic
    def add_item(self, template_id, payload):
        template = self._get(template_id)
        data = dict(payload)
        data['template'] = template.pk
        if data.get('parent_item'):
            if not PlanningTemplateItem.objects.filter(pk=data['parent_item'], template=template).exists():
                raise ValidationError("parent_item must belong to the same template.")
        serializer = PlanningTemplateItemSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        self._log('UPDATE', template, operation=f"Template item added: {instance.name}",
                  additional_context={'event': 'template_item_added'})
        return PlanningTemplateItemSerializer(instance).data

    @transaction.atomic
    def delete_item(self, template_id, item_id):
        template = self._get(template_id)
        try:
            item = PlanningTemplateItem.objects.get(pk=item_id, template=template)
        except PlanningTemplateItem.DoesNotExist:
            raise ValidationError("Template item not found for this template.")
        item.delete()
        self._log('UPDATE', template, operation="Template item removed",
                  additional_context={'event': 'template_item_removed'})
        return "Template item removed successfully."

    def history(self, template_id):
        obj = self._get(template_id)
        return build_object_history(obj, {'template_id': str(obj.id), 'name': obj.name, 'template_type': obj.template_type})


class PlanningProfileUtils(_BasePlanningUtils):

    def utility_information(self):
        """
        MetadataBuilder contract: ``?static=true`` -> choices and ``companies``;
        ``programs`` / ``business_units`` / ``categories`` / ``strategic_goals`` -> the
        company of ``?project=<code>`` (or ``company_id``), paged.
        """
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            builder.add_choices('priority_levels', ProjectPlanningProfile.PRIORITY_CHOICES)
            builder.add_choices('health_statuses', ProjectPlanningProfile.HEALTH_CHOICES)
            builder.add_companies(self.user_companies)
        for key, model in (('programs', Program), ('business_units', BusinessUnit), ('categories', ProjectCategory)):
            if builder.wants(key):
                builder.add_list(key, model.objects.filter(company__id=builder.require_project_company()).order_by('name'),
                                 ['id', 'code', 'name'], ['code', 'name'])
        if builder.wants('strategic_goals'):
            builder.add_list('strategic_goals',
                             StrategicGoal.objects.filter(company__id=builder.require_project_company()).order_by('title'),
                             ['id', 'title'], ['title'])
        return builder.build()

    def _get_project(self, project_code):
        try:
            project = Project.objects.select_related('project_type__company').get(project_code=project_code)
        except Project.DoesNotExist:
            raise ValidationError(f"Project {project_code} not found.")
        company = getattr(getattr(project, 'project_type', None), 'company', None)
        if company:
            SystemManager._check_user_company_permission(self.user_companies, company.pk)
        return project

    @transaction.atomic
    def set_planning_profile(self, project_code, payload):
        project = self._get_project(project_code)
        profile, created = ProjectPlanningProfile.objects.get_or_create(project=project)
        previous = ProjectPlanningProfileSerializer(profile).data
        serializer = ProjectPlanningProfileSerializer(profile, data=payload, partial=True)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        action = 'CREATE' if created else 'UPDATE'
        kwargs = {} if created else {'changes': self._changes(previous, ProjectPlanningProfileSerializer(instance).data)}
        self._log(action, instance, **kwargs)
        return ProjectPlanningProfileSerializer(instance).data

    def get_planning_profile(self, project_code):
        project = self._get_project(project_code)
        profile = getattr(project, 'planning_profile', None)
        if not profile:
            raise ProjectPlanningProfile.DoesNotExist("No planning profile set for this project.")
        return ProjectPlanningProfileSerializer(profile).data

    def get_aligned_goals(self, project_code):
        project = self._get_project(project_code)
        qs = project.strategic_alignments.select_related('strategic_goal').order_by('-created_at')
        return ProjectStrategicAlignmentSerializer(qs, many=True).data

    def get_projects(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            search = self.request.query_params.get('search')
            qs = Project.objects.filter(project_type__company__id=company_id,
                                        project_location__in=self.user_access_service_utils.get_user_location()[1])
            if search:
                qs = qs.filter(
                    Q(project_code__icontains=search)|
                    Q(project_name__icontains=search)
                )
            paginator = Pagination()
            page = paginator.paginate_queryset(qs, self.request)
            return paginator.get_paginated_response(ProjectListSerializer(page, many=True).data)
            
        except Exception:
            raise

    @transaction.atomic
    def align_goal(self, project_code, payload):
        project = self._get_project(project_code)
        goal_id = payload.get('strategic_goal')
        if not goal_id:
            raise ValidationError("strategic_goal is required.")
        try:
            goal = StrategicGoal.objects.get(id=goal_id)
        except StrategicGoal.DoesNotExist:
            raise ValidationError("Strategic goal not found.")
        SystemManager._check_user_company_permission(self.user_companies, goal.company.pk)
        alignment, created = ProjectStrategicAlignment.objects.update_or_create(
            project=project, strategic_goal=goal,
            defaults={'contribution_weight': payload.get('contribution_weight', 0), 'notes': payload.get('notes')},
        )
        self._log('CREATE' if created else 'UPDATE', alignment,
                  operation=f"Aligned project to goal {goal.title}")
        return ProjectStrategicAlignmentSerializer(alignment).data

    @transaction.atomic
    def unalign_goal(self, project_code, goal_id):
        project = self._get_project(project_code)
        try:
            alignment = ProjectStrategicAlignment.objects.get(project=project, strategic_goal__id=goal_id)
        except ProjectStrategicAlignment.DoesNotExist:
            raise ValidationError("Alignment not found.")
        self._log('DELETE', alignment, operation="Removed strategic alignment")
        alignment.delete()
        return "Goal alignment removed successfully."
