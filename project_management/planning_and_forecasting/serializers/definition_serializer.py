from rest_framework import serializers

from ..models import (
    Portfolio, Program, ProgramProject, BusinessUnit, ProjectCategory,
    StrategicGoal, ProjectStrategicAlignment, ProjectPlanningProfile,
    PlanningTemplate, PlanningTemplateItem,
)


# ----------------- Portfolio -----------------
class PortfolioListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    owner_name = serializers.CharField(source='owner.employee_full_name', read_only=True)
    program_count = serializers.SerializerMethodField()
    health = serializers.SerializerMethodField()

    class Meta:
        model = Portfolio
        fields = [
            'id', 'company', 'company_name', 'name', 'code', 'status',
            'owner', 'owner_name', 'start_date', 'end_date', 'program_count',
            'health', 'created_at',
        ]

    def get_program_count(self, obj):
        return obj.programs.count()

    def get_health(self, obj):
        """
        Latest rolled-up RAG for this portfolio.

        The hierarchy card renders `portfolio.health || 'not_planned'`, and the
        list payload never carried the field — so a portfolio the cockpit called
        "At Risk" was listed here as "Not Planned" forever.
        """
        from ..models import DashboardKPISnapshot
        return (DashboardKPISnapshot.objects
                .filter(scope_level='portfolio', scope_ref=str(obj.id))
                .order_by('-as_of_date')
                .values_list('health', flat=True)
                .first())


class PortfolioDetailSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    owner_name = serializers.CharField(source='owner.employee_full_name', read_only=True)
    program_count = serializers.SerializerMethodField()
    health = serializers.SerializerMethodField()

    class Meta:
        model = Portfolio
        fields = [
            'id', 'company', 'company_name', 'name', 'code', 'description',
            'owner', 'owner_name', 'status', 'start_date', 'end_date',
            'program_count', 'health', 'created_by', 'created_at', 'updated_at',
        ]

    def get_program_count(self, obj):
        return obj.programs.count()

    def get_health(self, obj):
        """
        Latest rolled-up RAG for this portfolio.

        The hierarchy card renders `portfolio.health || 'not_planned'`, and this
        serializer never carried the field — so a portfolio the cockpit called
        "At Risk" was listed here as "Not Planned" forever.
        """
        from ..models import DashboardKPISnapshot
        snapshot = (DashboardKPISnapshot.objects
                    .filter(scope_level='portfolio', scope_ref=str(obj.id))
                    .order_by('-as_of_date')
                    .values_list('health', flat=True)
                    .first())
        return snapshot


class PortfolioWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Portfolio
        fields = [
            'id', 'company', 'name', 'code', 'description', 'owner',
            'status', 'start_date', 'end_date', 'created_by',
        ]
        read_only_fields = ['id']
        extra_kwargs = {'code': {'required': False}}

    def validate(self, data):
        start = data.get('start_date', getattr(self.instance, 'start_date', None))
        end = data.get('end_date', getattr(self.instance, 'end_date', None))
        if start and end and end < start:
            raise serializers.ValidationError({'end_date': 'End date cannot be before start date.'})
        return data


# ----------------- Program -----------------
class ProgramListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    manager_name = serializers.CharField(source='manager.employee_full_name', read_only=True)
    portfolio_name = serializers.CharField(source='portfolio.name', read_only=True)
    project_count = serializers.SerializerMethodField()

    class Meta:
        model = Program
        fields = [
            'id', 'company', 'company_name', 'portfolio', 'portfolio_name',
            'name', 'code', 'status', 'manager', 'manager_name', 'project_count', 'created_at',
        ]

    def get_project_count(self, obj):
        return obj.program_projects.count()


class ProgramProjectSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    project_code = serializers.CharField(source='project.project_code', read_only=True)

    class Meta:
        model = ProgramProject
        fields = ['id', 'program', 'project', 'project_name', 'project_code', 'sort_order', 'created_at']
        read_only_fields = ['id', 'created_at']


class ProgramDetailSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    manager_name = serializers.CharField(source='manager.employee_full_name', read_only=True)
    portfolio_name = serializers.CharField(source='portfolio.name', read_only=True)
    projects = serializers.SerializerMethodField()

    class Meta:
        model = Program
        fields = [
            'id', 'company', 'company_name', 'portfolio', 'portfolio_name',
            'name', 'code', 'description', 'manager', 'manager_name', 'status',
            'strategic_intent', 'projects', 'created_by', 'created_at', 'updated_at',
        ]

    def get_projects(self, obj):
        links = obj.program_projects.select_related('project').order_by('sort_order')
        return ProgramProjectSerializer(links, many=True).data


class ProgramWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Program
        fields = [
            'id', 'company', 'portfolio', 'name', 'code', 'description',
            'manager', 'status', 'strategic_intent', 'created_by',
        ]
        read_only_fields = ['id']
        extra_kwargs = {'code': {'required': False}}


# ----------------- Reference data -----------------
class BusinessUnitSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    head_name = serializers.CharField(source='head.employee_full_name', read_only=True)

    class Meta:
        model = BusinessUnit
        fields = ['id', 'company', 'company_name', 'name', 'code', 'head', 'head_name', 'is_active', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']
        extra_kwargs = {'code': {'required': False}}


class ProjectCategorySerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    parent_name = serializers.CharField(source='parent_category.name', read_only=True)

    class Meta:
        model = ProjectCategory
        fields = ['id', 'company', 'company_name', 'name', 'code', 'parent_category', 'parent_name', 'is_active', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']
        extra_kwargs = {'code': {'required': False}}


class StrategicGoalSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)

    class Meta:
        model = StrategicGoal
        fields = [
            'id', 'company', 'company_name', 'portfolio', 'title', 'description',
            'target_metric', 'target_value', 'unit', 'target_date', 'status',
            'created_by', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


# ----------------- Planning profile & alignment -----------------
class ProjectPlanningProfileSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    program_name = serializers.CharField(source='program.name', read_only=True)
    category_name = serializers.CharField(source='category.name', read_only=True)
    business_unit_name = serializers.CharField(source='business_unit.name', read_only=True)

    class Meta:
        model = ProjectPlanningProfile
        fields = [
            'id', 'project', 'project_name', 'program', 'program_name',
            'category', 'category_name', 'business_unit', 'business_unit_name',
            'department_ref_id', 'priority', 'planned_start', 'planned_end',
            'health', 'created_by', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'project', 'created_at', 'updated_at']


class ProjectStrategicAlignmentSerializer(serializers.ModelSerializer):
    goal_title = serializers.CharField(source='strategic_goal.title', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)

    class Meta:
        model = ProjectStrategicAlignment
        fields = ['id', 'project', 'project_name', 'strategic_goal', 'goal_title', 'contribution_weight', 'notes', 'created_at']
        read_only_fields = ['id', 'created_at']


# ----------------- Planning templates -----------------
class PlanningTemplateItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = PlanningTemplateItem
        fields = [
            'id', 'template', 'parent_item', 'item_type', 'name', 'wbs_code',
            'default_duration_days', 'default_offset_days', 'sort_order', 'default_role',
        ]
        read_only_fields = ['id']


class PlanningTemplateListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    # The label, beside the raw value -- every other choice field here ships
    # one. Without it the list had only 'wbs' to print and title-cased it to
    # "Wbs", while the picker that set it said "WBS".
    template_type_display = serializers.CharField(source='get_template_type_display', read_only=True)
    item_count = serializers.SerializerMethodField()

    class Meta:
        model = PlanningTemplate
        fields = ['id', 'company', 'company_name', 'name', 'template_type',
                  'template_type_display', 'category', 'is_active', 'item_count', 'created_at']

    def get_item_count(self, obj):
        return obj.items.count()


class PlanningTemplateDetailSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    template_type_display = serializers.CharField(source='get_template_type_display', read_only=True)
    items = PlanningTemplateItemSerializer(many=True, read_only=True)

    class Meta:
        model = PlanningTemplate
        fields = ['id', 'company', 'company_name', 'name', 'template_type',
                  'template_type_display', 'category', 'description', 'is_active', 'items',
                  'created_by', 'created_at', 'updated_at']


class PlanningTemplateWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = PlanningTemplate
        fields = ['id', 'company', 'name', 'template_type', 'category', 'description', 'is_active', 'created_by']
        read_only_fields = ['id']
