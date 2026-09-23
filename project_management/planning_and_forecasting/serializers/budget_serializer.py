from rest_framework import serializers

from ..models import (
    ProjectBudget, BudgetVersion, BudgetCategory, BudgetLine, BudgetCostCenterAllocation,
    BudgetActualLink, BudgetVariance, CashflowPlan, CashflowBucket, RollingForecast,
)
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

# ----------------- ProjectBudget -----------------
class ProjectBudgetListSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    base_currency_code = serializers.CharField(source='base_currency.code', read_only=True)
    version_count = serializers.SerializerMethodField()

    class Meta:
        model = ProjectBudget
        fields = [
            'id', 'project', 'project_name', 'company', 'company_name', 'title', 'code',
            'base_currency', 'base_currency_code', 'budget_class', 'status',
            'linked_schedule', 'version_count', 'created_at',
        ]

    def get_version_count(self, obj):
        return obj.versions.count()


class ProjectBudgetDetailSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    base_currency_code = serializers.CharField(source='base_currency.code', read_only=True)
    current_version = serializers.SerializerMethodField()

    class Meta:
        model = ProjectBudget
        fields = [
            'id', 'project', 'project_name', 'company', 'company_name', 'title', 'code',
            'base_currency', 'base_currency_code', 'budget_class', 'status',
            'linked_schedule', 'description', 'current_version', 'created_at', 'updated_at',
        ]

    def get_current_version(self, obj):
        version = obj.versions.filter(is_current=True).order_by('-version_no').first()
        return BudgetVersionListSerializer(version).data if version else None


class ProjectBudgetWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProjectBudget
        fields = [
            'id', 'project', 'company', 'title', 'code', 'base_currency',
            'budget_class', 'status', 'linked_schedule', 'description',
        ]
        read_only_fields = ['id', 'company']
        extra_kwargs = {'code': {'required': False}, 'project': {'required': False}}


# ----------------- BudgetVersion -----------------
class BudgetVersionListSerializer(serializers.ModelSerializer):
    budget_title = serializers.CharField(source='budget.title', read_only=True)

    class Meta:
        model = BudgetVersion
        fields = [
            'id', 'budget', 'budget_title', 'version_no', 'version_type', 'status',
            'is_baseline', 'is_current', 'total_planned_cost', 'contingency_amount',
            'parent_version', 'created_at',
        ]


class BudgetVersionDetailSerializer(serializers.ModelSerializer):
    budget_title = serializers.CharField(source='budget.title', read_only=True)
    line_count = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()
    can_freeze = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta:
        model = BudgetVersion
        fields = [
            'id', 'budget', 'budget_title', 'version_no', 'version_type', 'status',
            'is_baseline', 'is_current', 'description', 'total_planned_cost', 'contingency_amount',
            'parent_version', 'frozen_at', 'frozen_by', 'approved_at', 'approved_by',
            'line_count', 'created_at', 'updated_at',
            'can_submit','can_freeze',
            'signatory_details','signatory_history'
        ]

    def get_can_submit(self,obj):
        if obj.status == 'draft':
            return True
        return False
    
    def get_can_freeze(self,obj):
        if obj.status == 'approved':
            return True
        return False

    def get_line_count(self, obj):
        return obj.lines.count()
    
    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)



class BudgetVersionWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = BudgetVersion
        fields = ['id', 'budget', 'version_type', 'description', 'contingency_amount']
        read_only_fields = ['id']


# ----------------- BudgetCategory -----------------
class BudgetCategorySerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    parent_name = serializers.CharField(source='parent.name', read_only=True)

    class Meta:
        model = BudgetCategory
        fields = [
            'id', 'company', 'name', 'code', 'cost_nature', 'parent', 'parent_name',
            'default_gl_account', 'is_active', 'company_name', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'company', 'created_at', 'updated_at']
        extra_kwargs = {'code': {'required': False}}


# ----------------- BudgetLine -----------------
class BudgetLineSerializer(serializers.ModelSerializer):
    category_name = serializers.CharField(source='category.name', read_only=True)
    task_name = serializers.CharField(source='schedule_task.task_name', read_only=True)
    currency_code = serializers.CharField(source='currency.code', read_only=True)
    cost_center_name = serializers.CharField(source='cost_center.cost_center_name', read_only=True)
    # Every other FK here ships its display text; `unit` did not, so the lines
    # table printed the raw id beside the quantity ("1,850.000 4e81999").
    unit_symbol = serializers.CharField(source='unit.symbol', read_only=True)

    class Meta:
        model = BudgetLine
        fields = [
            'id', 'version', 'category', 'category_name', 'cost_nature', 'cost_type',
            'schedule_task', 'task_name', 'scope_item', 'cost_center', 'cost_center_name',
            'profit_center', 'department_ref', 'gl_account', 'boq_budget_line', 'description',
            'quantity', 'unit', 'unit_symbol', 'unit_rate', 'currency', 'currency_code', 'fx_rate',
            'planned_amount', 'planned_amount_base', 'tax_code', 'tax_amount', 'vat_amount',
            'sort_order', 'created_at', 'updated_at',
        ]
        read_only_fields = [
            'id', 'planned_amount', 'planned_amount_base', 'fx_rate',
            'tax_amount', 'vat_amount', 'created_at', 'updated_at',
        ]


class BudgetLineWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = BudgetLine
        fields = [
            'id', 'version', 'category', 'cost_nature', 'cost_type', 'schedule_task',
            'scope_item', 'cost_center', 'profit_center', 'department_ref', 'gl_account',
            'boq_budget_line', 'description', 'quantity', 'unit', 'unit_rate', 'currency',
            'fx_rate', 'tax_code', 'sort_order',
        ]
        read_only_fields = ['id']
        extra_kwargs = {'fx_rate': {'required': False}}


# ----------------- BudgetActualLink / BudgetVariance -----------------
class BudgetActualLinkSerializer(serializers.ModelSerializer):
    class Meta:
        model = BudgetActualLink
        fields = [
            'id', 'budget_line', 'actual_source', 'actual_reference_id',
            'actual_amount_base', 'actual_date', 'description', 'synced_at',
        ]
        read_only_fields = fields


class BudgetVarianceSerializer(serializers.ModelSerializer):
    cost_center_name = serializers.CharField(source='cost_center.cost_center_name', read_only=True)

    class Meta:
        model = BudgetVariance
        fields = [
            'id', 'version', 'cost_type', 'cost_center', 'cost_center_name', 'as_of_date',
            'planned_base', 'committed_base', 'actual_base', 'variance_base', 'variance_pct',
            'computed_at',
        ]
        read_only_fields = fields


# ----------------- Cashflow -----------------
class CashflowBucketSerializer(serializers.ModelSerializer):
    class Meta:
        model = CashflowBucket
        fields = [
            'id', 'plan', 'bucket_date', 'inflow_amount', 'outflow_amount',
            'net_amount', 'cumulative_amount', 'cost_type', 'source',
        ]
        read_only_fields = fields


class CashflowPlanSerializer(serializers.ModelSerializer):
    buckets = CashflowBucketSerializer(many=True, read_only=True)
    currency_code = serializers.CharField(source='currency.code', read_only=True)

    class Meta:
        model = CashflowPlan
        fields = [
            'id', 'budget', 'version', 'period', 'start_date', 'end_date',
            'currency', 'currency_code', 'pushed_to_forecast', 'buckets', 'created_at',
        ]
        read_only_fields = fields


# ----------------- RollingForecast -----------------
class RollingForecastSerializer(serializers.ModelSerializer):
    class Meta:
        model = RollingForecast
        fields = [
            'id', 'budget', 'version', 'as_of_date', 'bac_base', 'actual_base', 'cpi',
            'etc_base', 'eac_base', 'method', 'confidence', 'created_at',
            'percent_complete', 'estimated_percent_complete',
            'units_completed', 'units_budgeted', 'estimate_to_finish',
        ]
        read_only_fields = fields


# ----------------- BudgetCostCenterAllocation -----------------
class BudgetAllocationSerializer(serializers.ModelSerializer):
    cost_center_name = serializers.CharField(source='cost_center.cost_center_name', read_only=True)
    profit_center_name = serializers.CharField(source='profit_center.cost_center_name', read_only=True)

    class Meta:
        model = BudgetCostCenterAllocation
        fields = [
            'id', 'version', 'cost_center', 'cost_center_name', 'profit_center', 'profit_center_name',
            'department_ref', 'allocation_pct', 'amount_base', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'amount_base', 'created_at', 'updated_at']
