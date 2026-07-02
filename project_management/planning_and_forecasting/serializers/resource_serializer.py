from rest_framework import serializers

from ..models import (
    Resource, Team, TeamMember, Skill, ResourceSkill, ResourceRate,
    ResourceAvailability, ResourceShift, ResourceAssignment,
    CapacityBucket, ResourceUtilisationFact, ResourceConflict, ResourceRecommendation,
)


# ----------------- Resource -----------------
class ResourceListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    employee_name = serializers.CharField(source='employee.employee_full_name', read_only=True)
    default_calendar_name = serializers.CharField(source='default_calendar.name', read_only=True)

    class Meta:
        model = Resource
        fields = [
            'id', 'company', 'company_name', 'resource_type', 'name', 'code',
            'reference_source', 'reference_id', 'employee', 'employee_name',
            'is_consumable', 'default_calendar', 'default_calendar_name',
            'home_location_ref', 'department_ref', 'status', 'capacity_per_day', 'created_at',
        ]


class ResourceDetailSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    employee_name = serializers.CharField(source='employee.employee_full_name', read_only=True)
    default_calendar_name = serializers.CharField(source='default_calendar.name', read_only=True)
    unit_of_measure_symbol = serializers.CharField(source='unit_of_measure.symbol', read_only=True)
    skill_count = serializers.SerializerMethodField()

    class Meta:
        model = Resource
        fields = [
            'id', 'company', 'company_name', 'resource_type', 'name', 'code',
            'reference_source', 'reference_id', 'employee', 'employee_name',
            'unit_of_measure', 'unit_of_measure_symbol', 'is_consumable',
            'default_calendar', 'default_calendar_name', 'home_location_ref',
            'department_ref', 'status', 'capacity_per_day', 'skill_count',
            'created_at', 'updated_at',
        ]

    def get_skill_count(self, obj):
        return obj.skills.count()


class ResourceWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Resource
        fields = [
            'id', 'company', 'resource_type', 'name', 'code', 'reference_source',
            'reference_id', 'employee', 'unit_of_measure', 'is_consumable',
            'default_calendar', 'home_location_ref', 'department_ref', 'status', 'capacity_per_day',
        ]
        read_only_fields = ['id']
        extra_kwargs = {'code': {'required': False}}

    def validate(self, data):
        resource_type = data.get('resource_type', getattr(self.instance, 'resource_type', None))
        employee = data.get('employee', getattr(self.instance, 'employee', None))
        if resource_type == 'personnel' and not employee:
            raise serializers.ValidationError(
                {'employee': 'A personnel resource must reference an employee snapshot.'})
        return data


# ----------------- Team / TeamMember -----------------
class TeamMemberSerializer(serializers.ModelSerializer):
    resource_name = serializers.CharField(source='resource.name', read_only=True)
    resource_type = serializers.CharField(source='resource.resource_type', read_only=True)

    class Meta:
        model = TeamMember
        fields = [
            'id', 'team', 'resource', 'resource_name', 'resource_type', 'role_in_team',
            'allocation_default', 'active_from', 'active_to', 'created_at',
        ]
        read_only_fields = ['id', 'created_at']


class TeamListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    lead_name = serializers.CharField(source='lead.employee_full_name', read_only=True)
    member_count = serializers.SerializerMethodField()

    class Meta:
        model = Team
        fields = [
            'id', 'company', 'company_name', 'name', 'code', 'lead', 'lead_name',
            'department_ref', 'is_active', 'member_count', 'created_at',
        ]

    def get_member_count(self, obj):
        return obj.members.count()


class TeamDetailSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    lead_name = serializers.CharField(source='lead.employee_full_name', read_only=True)
    members = TeamMemberSerializer(many=True, read_only=True)

    class Meta:
        model = Team
        fields = [
            'id', 'company', 'company_name', 'name', 'code', 'lead', 'lead_name',
            'department_ref', 'is_active', 'members', 'created_at', 'updated_at',
        ]


class TeamWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Team
        fields = ['id', 'company', 'name', 'code', 'lead', 'department_ref', 'is_active']
        read_only_fields = ['id']
        extra_kwargs = {'code': {'required': False}}


# ----------------- Skill / ResourceSkill -----------------
class SkillSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)

    class Meta:
        model = Skill
        fields = [
            'id', 'company', 'company_name', 'name', 'code', 'category',
            'description', 'is_active', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
        extra_kwargs = {'code': {'required': False}}


class ResourceSkillSerializer(serializers.ModelSerializer):
    skill_name = serializers.CharField(source='skill.name', read_only=True)
    skill_category = serializers.CharField(source='skill.category', read_only=True)
    resource_name = serializers.CharField(source='resource.name', read_only=True)

    class Meta:
        model = ResourceSkill
        fields = [
            'id', 'resource', 'resource_name', 'skill', 'skill_name', 'skill_category',
            'proficiency', 'proficiency_score', 'certified', 'certified_until',
            'source', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'proficiency_score', 'created_at', 'updated_at']


# ----------------- ResourceRate -----------------
class ResourceRateSerializer(serializers.ModelSerializer):
    resource_name = serializers.CharField(source='resource.name', read_only=True)

    class Meta:
        model = ResourceRate
        fields = [
            'id', 'resource', 'resource_name', 'rate_type', 'currency', 'hourly_rate',
            'daily_rate', 'cost_basis', 'effective_from', 'effective_to', 'source',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate(self, data):
        start = data.get('effective_from', getattr(self.instance, 'effective_from', None))
        end = data.get('effective_to', getattr(self.instance, 'effective_to', None))
        if start and end and end < start:
            raise serializers.ValidationError({'effective_to': 'effective_to cannot be before effective_from.'})
        return data


# ----------------- Availability / Shift -----------------
class ResourceAvailabilitySerializer(serializers.ModelSerializer):
    class Meta:
        model = ResourceAvailability
        fields = [
            'id', 'resource', 'date', 'available_hours', 'reason', 'source',
            'reference_id', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class ResourceShiftSerializer(serializers.ModelSerializer):
    shift_name = serializers.CharField(source='shift.shift_name', read_only=True)

    class Meta:
        model = ResourceShift
        fields = ['id', 'resource', 'shift', 'shift_name', 'date', 'hrm_shift_ref', 'created_at']
        read_only_fields = ['id', 'created_at']


# ----------------- Assignment -----------------
class ResourceAssignmentSerializer(serializers.ModelSerializer):
    resource_name = serializers.CharField(source='resource.name', read_only=True)
    employee_name = serializers.CharField(source='employee.employee_full_name', read_only=True)
    task_name = serializers.CharField(source='task.task_name', read_only=True)

    class Meta:
        model = ResourceAssignment
        fields = [
            'id', 'task', 'task_name', 'resource', 'resource_name', 'employee', 'employee_name',
            'role', 'allocation_percentage', 'assigned_from', 'assigned_to',
            'planned_hours', 'actual_hours', 'planned_units',
            'rate_snapshot', 'currency', 'planned_cost', 'actual_cost',
            'booking_type', 'status', 'notes', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'rate_snapshot', 'planned_cost', 'currency', 'created_at', 'updated_at']


class ResourceAssignmentWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = ResourceAssignment
        fields = [
            'id', 'task', 'resource', 'employee', 'role', 'allocation_percentage',
            'assigned_from', 'assigned_to', 'planned_hours', 'actual_hours',
            'planned_units', 'booking_type', 'status', 'notes',
        ]
        read_only_fields = ['id']

    def validate(self, data):
        start = data.get('assigned_from', getattr(self.instance, 'assigned_from', None))
        end = data.get('assigned_to', getattr(self.instance, 'assigned_to', None))
        if start and end and end < start:
            raise serializers.ValidationError({'assigned_to': 'assigned_to cannot be before assigned_from.'})
        return data


# ----------------- Capacity / Utilisation / Conflict -----------------
class CapacityBucketSerializer(serializers.ModelSerializer):
    class Meta:
        model = CapacityBucket
        fields = ['id', 'plan', 'resource', 'bucket_date', 'available_hours',
                  'demand_hours', 'allocation_pct', 'overallocation_hours']


class ResourceUtilisationFactSerializer(serializers.ModelSerializer):
    resource_name = serializers.CharField(source='resource.name', read_only=True)

    class Meta:
        model = ResourceUtilisationFact
        fields = [
            'id', 'resource', 'resource_name', 'period_date', 'available_hours',
            'allocated_hours', 'actual_hours', 'utilisation_pct', 'billable_hours',
            'bench_hours', 'computed_at',
        ]


class ResourceConflictSerializer(serializers.ModelSerializer):
    resource_name = serializers.CharField(source='resource.name', read_only=True)

    class Meta:
        model = ResourceConflict
        fields = [
            'id', 'resource', 'resource_name', 'conflict_type', 'period_start',
            'period_end', 'severity', 'detail', 'status', 'detected_at',
            'resolved_at', 'resolved_by',
        ]
        read_only_fields = ['id', 'detected_at']


class ResourceRecommendationSerializer(serializers.ModelSerializer):
    recommended_resource_name = serializers.CharField(source='recommended_resource.name', read_only=True)
    resource_type = serializers.CharField(source='recommended_resource.resource_type', read_only=True)
    task_name = serializers.CharField(source='task.task_name', read_only=True)
    skill_name = serializers.CharField(source='required_skill.name', read_only=True)

    class Meta:
        model = ResourceRecommendation
        fields = [
            'id', 'task', 'task_name', 'required_skill', 'skill_name',
            'recommended_resource', 'recommended_resource_name', 'resource_type',
            'score', 'rationale', 'recommendation_type', 'status', 'generated_by',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
