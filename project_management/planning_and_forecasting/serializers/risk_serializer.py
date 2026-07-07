from rest_framework import serializers

from ..models import (
    RiskMatrixConfig, RiskCategory, Risk, RiskResponse, RiskEscalation,
    Issue, Assumption, Constraint, PlanningDependency, RootCauseAnalysis, LessonLearned,
)
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

# ----------------- RiskMatrixConfig -----------------
class RiskMatrixConfigSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)

    class Meta:
        model = RiskMatrixConfig
        fields = [
            'id', 'company', 'company_name', 'name', 'probability_levels', 'impact_levels',
            'scoring', 'threshold_low', 'threshold_medium', 'threshold_high', 'threshold_critical',
            'is_default', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'company', 'created_at', 'updated_at']


# ----------------- RiskCategory -----------------
class RiskCategorySerializer(serializers.ModelSerializer):
    parent_name = serializers.CharField(source='parent.name', read_only=True)

    class Meta:
        model = RiskCategory
        fields = [
            'id', 'company', 'company_name', 'name', 'code', 'parent', 'parent_name',
            'is_active', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'company', 'created_at', 'updated_at']
        extra_kwargs = {'code': {'required': False}}

    company_name = serializers.CharField(source='company.company_name', read_only=True)


# ----------------- Risk -----------------
class RiskListSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source='category.name', read_only=True)
    owner_name = serializers.CharField(source='owner.employee_full_name', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)

    class Meta:
        model = Risk
        fields = [
            'id', 'risk_ref', 'level', 'title', 'risk_type', 'category', 'category_name',
            'project', 'project_name', 'probability_level', 'impact_level', 'inherent_score',
            'residual_score', 'priority', 'status', 'response_strategy',
            'owner', 'owner_name', 'schedule_impact_days', 'cost_impact_amount',
            'next_review_date', 'created_at',
        ]


class RiskDetailSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source='category.name', read_only=True)
    owner_name = serializers.CharField(source='owner.employee_full_name', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    portfolio_name = serializers.CharField(source='portfolio.name', read_only=True)
    program_name = serializers.CharField(source='program.name', read_only=True)
    can_submit = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()


    class Meta:
        model = Risk
        fields = [
            'id', 'company', 'risk_ref', 'level', 'portfolio', 'portfolio_name',
            'program', 'program_name', 'project', 'project_name', 'task',
            'category', 'category_name', 'title', 'description', 'risk_type', 'cause', 'effect',
            'probability_level', 'impact_level', 'impact_areas', 'inherent_score',
            'schedule_impact_days', 'cost_impact_amount', 'status', 'response_strategy',
            'owner', 'owner_name', 'identified_by', 'identified_date', 'review_date', 'next_review_date',
            'residual_probability_level', 'residual_impact_level', 'residual_score', 'priority',
            'acceptance_justification', 'closure_reason', 'closed_at',
            'created_by', 'created_at', 'updated_at',
            'can_submit',
            'signatory_details', 'signatory_history',
        ]
    
    def get_can_submit(self, obj):
        if obj.response_strategy == 'accept' and obj.status not in ('accepted','closed'):
            return True
        return False

    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)


class RiskWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Risk
        fields = [
            'id', 'company', 'risk_ref', 'level', 'portfolio', 'program', 'project', 'task',
            'category', 'title', 'description', 'risk_type', 'cause', 'effect',
            'probability_level', 'impact_level', 'impact_areas',
            'schedule_impact_days', 'cost_impact_amount', 'status', 'response_strategy',
            'owner', 'identified_by', 'identified_date', 'review_date', 'next_review_date',
            'residual_probability_level', 'residual_impact_level',
            'acceptance_justification',
        ]
        read_only_fields = ['id', 'company', 'risk_ref']
        extra_kwargs = {'title': {'required': False}, 'level': {'required': False}}


# ----------------- RiskResponse -----------------
class RiskResponseSerializer(serializers.ModelSerializer):
    owner_name = serializers.CharField(source='owner.employee_full_name', read_only=True)
    risk_ref = serializers.CharField(source='risk.risk_ref', read_only=True)

    class Meta:
        model = RiskResponse
        fields = [
            'id', 'risk', 'risk_ref', 'response_kind', 'action_description', 'owner', 'owner_name',
            'due_date', 'status', 'approval_status', 'cost_estimate', 'effectiveness',
            'trigger_condition', 'approved_at', 'created_by', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'approval_status', 'approved_at', 'created_at', 'updated_at']
    
class RiskResponseDetailSerializer(serializers.ModelSerializer):
    owner_name = serializers.CharField(source='owner.employee_full_name', read_only=True)
    risk_ref = serializers.CharField(source='risk.risk_ref', read_only=True)
    can_submit = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta:
        model = RiskResponse
        fields = [
            'id', 'risk', 'risk_ref', 'response_kind', 'action_description', 'owner', 'owner_name',
            'due_date', 'status', 'approval_status', 'cost_estimate', 'effectiveness',
            'trigger_condition', 'approved_at', 'created_by', 'created_at', 'updated_at',
            'can_submit',
            'signatory_details', 'signatory_history',
        ]
        read_only_fields = ['id', 'approval_status', 'approved_at', 'created_at', 'updated_at']

    def get_can_submit(self, obj):
        if obj.approval_status == 'not_submitted':
            return True
        return False

    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)


class RiskResponseWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = RiskResponse
        fields = [
            'id', 'risk', 'response_kind', 'action_description', 'owner', 'due_date',
            'status', 'cost_estimate', 'effectiveness', 'trigger_condition',
        ]
        read_only_fields = ['id']
        extra_kwargs = {'risk': {'required': False}}


# ----------------- RiskEscalation -----------------
class RiskEscalationSerializer(serializers.ModelSerializer):
    risk_ref = serializers.CharField(source='risk.risk_ref', read_only=True)
    escalated_to_name = serializers.CharField(source='escalated_to.employee_full_name', read_only=True)
    escalated_from_name = serializers.CharField(source='escalated_from.employee_full_name', read_only=True)

    class Meta:
        model = RiskEscalation
        fields = [
            'id', 'risk', 'risk_ref', 'escalated_from', 'escalated_from_name',
            'escalated_to', 'escalated_to_name', 'reason', 'level_before', 'level_after',
            'escalated_at', 'acknowledged_at', 'resolution', 'updated_at',
        ]
        read_only_fields = ['id', 'level_before', 'escalated_at', 'updated_at']


# ----------------- Issue -----------------
class IssueListSerializer(serializers.ModelSerializer):
    owner_name = serializers.CharField(source='owner.employee_full_name', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    source_risk_ref = serializers.CharField(source='source_risk.risk_ref', read_only=True)

    class Meta:
        model = Issue
        fields = [
            'id', 'issue_ref', 'level', 'title', 'severity', 'priority', 'status',
            'project', 'project_name', 'source_risk', 'source_risk_ref',
            'owner', 'owner_name', 'due_date', 'created_at',
        ]


class IssueDetailSerializer(serializers.ModelSerializer):
    owner_name = serializers.CharField(source='owner.employee_full_name', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)

    class Meta:
        model = Issue
        fields = [
            'id', 'company', 'issue_ref', 'level', 'portfolio', 'program', 'project', 'project_name',
            'task', 'source_risk', 'title', 'description', 'severity', 'priority', 'status',
            'owner', 'owner_name', 'raised_by', 'raised_date', 'due_date',
            'resolution', 'resolved_date', 'created_by', 'created_at', 'updated_at',
        ]


class IssueWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Issue
        fields = [
            'id', 'company', 'issue_ref', 'level', 'portfolio', 'program', 'project', 'task',
            'source_risk', 'title', 'description', 'severity', 'priority', 'status',
            'owner', 'raised_by', 'raised_date', 'due_date', 'resolution', 'resolved_date',
        ]
        read_only_fields = ['id', 'company', 'issue_ref']
        extra_kwargs = {'title': {'required': False}}


# ----------------- Assumption / Constraint / PlanningDependency -----------------
class AssumptionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Assumption
        fields = [
            'id', 'company', 'level', 'portfolio', 'program', 'project', 'task',
            'statement', 'validity', 'impact_if_false', 'status', 'owner',
            'created_by', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'company', 'created_at', 'updated_at']


class ConstraintSerializer(serializers.ModelSerializer):
    class Meta:
        model = Constraint
        fields = [
            'id', 'company', 'level', 'portfolio', 'program', 'project', 'task',
            'constraint_type', 'description', 'severity', 'status', 'owner',
            'created_by', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'company', 'created_at', 'updated_at']


class PlanningDependencySerializer(serializers.ModelSerializer):
    class Meta:
        model = PlanningDependency
        fields = [
            'id', 'company', 'level', 'portfolio', 'program', 'project', 'task',
            'dependency_type', 'depends_on_ref', 'description', 'status', 'needed_by_date', 'owner',
            'created_by', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'company', 'created_at', 'updated_at']


# ----------------- RootCauseAnalysis -----------------
class RootCauseAnalysisSerializer(serializers.ModelSerializer):
    target_type = serializers.CharField(source='content_type.model', read_only=True)

    class Meta:
        model = RootCauseAnalysis
        fields = [
            'id', 'company', 'content_type', 'object_id', 'target_type', 'method', 'analysis',
            'root_cause', 'corrective_action', 'preventive_action', 'analyst',
            'created_by', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'company', 'content_type', 'object_id', 'created_at', 'updated_at']


# ----------------- LessonLearned -----------------
class LessonLearnedSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source='category.name', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)

    class Meta:
        model = LessonLearned
        fields = [
            'id', 'company', 'project', 'project_name', 'source_type', 'source_ref',
            'category', 'category_name', 'title', 'what_happened', 'what_went_well',
            'what_to_improve', 'recommendation', 'tags', 'visibility',
            'created_by', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'company', 'created_at', 'updated_at']
