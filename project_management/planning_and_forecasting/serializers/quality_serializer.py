from rest_framework import serializers
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from ..models import (
    QualityStandard, QualityPlan, AcceptanceCriterion, Defect,
    InspectionPlan, InspectionItem, TestPlan, TestCase, Inspection,
    Checklist, ChecklistItem, ChecklistRun, ChecklistResult,
    NonConformanceReport, CorrectivePreventiveAction, AuditFinding, QualityKPISnapshot,
)


# ----------------- QualityStandard -----------------
class QualityStandardSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)

    class Meta:
        model = QualityStandard
        fields = [
            'id', 'company', 'company_name', 'name', 'code', 'standard_body',
            'reference_no', 'description', 'is_active',
            'created_by', 'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'company', 'created_at', 'updated_at']
        extra_kwargs = {'code': {'required': False}}


# ----------------- QualityPlan -----------------
class QualityPlanListSerializer(serializers.ModelSerializer):
    owner_name = serializers.CharField(source='owner.employee_full_name', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    program_name = serializers.CharField(source='program.name', read_only=True)
    standards_count = serializers.IntegerField(source='standards.count', read_only=True)

    class Meta:
        model = QualityPlan
        fields = [
            'id', 'title', 'status', 'level', 'project', 'project_name',
            'program', 'program_name', 'owner', 'owner_name', 'standards_count', 'created_at',
        ]


class QualityPlanDetailSerializer(serializers.ModelSerializer):
    owner_name = serializers.CharField(source='owner.employee_full_name', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    program_name = serializers.CharField(source='program.name', read_only=True)
    portfolio_name = serializers.CharField(source='portfolio.name', read_only=True)
    standards_detail = QualityStandardSerializer(source='standards', many=True, read_only=True)

    class Meta:
        model = QualityPlan
        fields = [
            'id', 'company', 'level', 'portfolio', 'portfolio_name', 'program', 'program_name',
            'project', 'project_name', 'task', 'title', 'objective', 'standards', 'standards_detail',
            'quality_policy', 'status', 'owner', 'owner_name',
            'created_by', 'created_at', 'updated_at',
        ]


class QualityPlanWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = QualityPlan
        fields = [
            'level', 'portfolio', 'program', 'project', 'task',
            'title', 'objective', 'standards', 'quality_policy', 'status', 'owner',
        ]


# ----------------- AcceptanceCriterion -----------------
class AcceptanceCriterionSerializer(serializers.ModelSerializer):
    unit_name = serializers.CharField(source='unit.name', read_only=True)
    verified_by_name = serializers.CharField(source='verified_by.employee_full_name', read_only=True)
    entity_type = serializers.CharField(source='content_type.model', read_only=True)

    class Meta:
        model = AcceptanceCriterion
        fields = [
            'id', 'quality_plan', 'entity_type', 'content_type', 'object_id',
            'criterion', 'metric', 'target_value', 'tolerance', 'unit', 'unit_name',
            'method', 'mandatory', 'status', 'verified_by', 'verified_by_name', 'verified_at',
            'created_by', 'created_at', 'updated_at',
        ]
        # content_type / object_id are resolved + set by the Utils layer from
        # entity_type / entity_id, never written directly by the client.
        read_only_fields = ['id', 'content_type', 'object_id', 'verified_at', 'created_at', 'updated_at']


# ----------------- Defect -----------------
class DefectListSerializer(serializers.ModelSerializer):
    assigned_to_name = serializers.CharField(source='assigned_to.employee_full_name', read_only=True)

    class Meta:
        model = Defect
        fields = [
            'id', 'defect_ref', 'title', 'severity', 'defect_type', 'status', 'found_in',
            'assigned_to', 'assigned_to_name', 'due_date', 'resolved_date', 'company', 'created_at',
        ]


class DefectDetailSerializer(serializers.ModelSerializer):
    entity_type = serializers.CharField(source='content_type.model', read_only=True)
    reported_by_name = serializers.CharField(source='reported_by.employee_full_name', read_only=True)
    assigned_to_name = serializers.CharField(source='assigned_to.employee_full_name', read_only=True)
    company_name = serializers.CharField(source='company.company_name', read_only=True)

    class Meta:
        model = Defect
        fields = [
            'id', 'company', 'company_name', 'defect_ref', 'entity_type', 'content_type', 'object_id',
            'title', 'description', 'severity', 'defect_type', 'status', 'found_in',
            'reported_by', 'reported_by_name', 'assigned_to', 'assigned_to_name',
            'found_date', 'due_date', 'resolved_date', 'rca',
            'created_by', 'created_at', 'updated_at',
        ]


class DefectWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Defect
        fields = [
            'title', 'description', 'severity', 'defect_type', 'found_in',
            'reported_by', 'assigned_to', 'found_date', 'due_date', 'rca',
        ]


# ----------------- InspectionItem -----------------
class InspectionItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = InspectionItem
        fields = ['id', 'plan', 'description', 'acceptance_criterion', 'method', 'sequence', 'mandatory']
        read_only_fields = ['id', 'plan']


# ----------------- InspectionPlan -----------------
class InspectionPlanListSerializer(serializers.ModelSerializer):
    owner_name = serializers.CharField(source='owner.employee_full_name', read_only=True)
    items_count = serializers.IntegerField(source='items.count', read_only=True)

    class Meta:
        model = InspectionPlan
        fields = ['id', 'title', 'inspection_type', 'frequency', 'standard', 'owner', 'owner_name',
                  'quality_plan', 'items_count', 'company', 'created_at']


class InspectionPlanDetailSerializer(serializers.ModelSerializer):
    entity_type = serializers.CharField(source='content_type.model', read_only=True)
    items = InspectionItemSerializer(many=True, read_only=True)

    class Meta:
        model = InspectionPlan
        fields = ['id', 'company', 'quality_plan', 'entity_type', 'content_type', 'object_id',
                  'title', 'inspection_type', 'frequency', 'standard', 'owner', 'items',
                  'created_by', 'created_at', 'updated_at']


class InspectionPlanWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = InspectionPlan
        fields = ['quality_plan', 'title', 'inspection_type', 'frequency', 'standard', 'owner']


# ----------------- TestCase -----------------
class TestCaseSerializer(serializers.ModelSerializer):
    class Meta:
        model = TestCase
        fields = ['id', 'test_plan', 'code', 'title', 'preconditions', 'steps', 'expected_result',
                  'acceptance_criterion', 'priority', 'sequence']
        read_only_fields = ['id', 'test_plan']
        extra_kwargs = {'code': {'required': False}}


# ----------------- TestPlan -----------------
class TestPlanListSerializer(serializers.ModelSerializer):
    owner_name = serializers.CharField(source='owner.employee_full_name', read_only=True)
    cases_count = serializers.IntegerField(source='cases.count', read_only=True)

    class Meta:
        model = TestPlan
        fields = ['id', 'title', 'test_type', 'environment', 'owner', 'owner_name',
                  'quality_plan', 'cases_count', 'company', 'created_at']


class TestPlanDetailSerializer(serializers.ModelSerializer):
    entity_type = serializers.CharField(source='content_type.model', read_only=True)
    cases = TestCaseSerializer(many=True, read_only=True)

    class Meta:
        model = TestPlan
        fields = ['id', 'company', 'quality_plan', 'entity_type', 'content_type', 'object_id',
                  'title', 'test_type', 'environment', 'owner', 'cases',
                  'created_by', 'created_at', 'updated_at']


class TestPlanWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = TestPlan
        fields = ['quality_plan', 'title', 'test_type', 'environment', 'owner']


# ----------------- Inspection (execution) -----------------
class InspectionListSerializer(serializers.ModelSerializer):
    inspector_name = serializers.CharField(source='inspector.employee_full_name', read_only=True)

    class Meta:
        model = Inspection
        fields = ['id', 'inspection_plan', 'result', 'score', 'inspection_date', 'inspector',
                  'inspector_name', 'linked_qc_ref', 'company', 'created_at']


class InspectionDetailSerializer(serializers.ModelSerializer):
    entity_type = serializers.CharField(source='content_type.model', read_only=True)
    inspector_name = serializers.CharField(source='inspector.employee_full_name', read_only=True)

    class Meta:
        model = Inspection
        fields = ['id', 'company', 'inspection_plan', 'entity_type', 'content_type', 'object_id',
                  'inspector', 'inspector_name', 'inspection_date', 'result', 'score',
                  'linked_qc_ref', 'remarks', 'created_by', 'created_at', 'updated_at']


class InspectionWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Inspection
        fields = ['inspection_plan', 'inspector', 'inspection_date', 'result', 'score',
                  'linked_qc_ref', 'remarks']


# ----------------- Checklist (template) -----------------
class ChecklistItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = ChecklistItem
        fields = ['id', 'checklist', 'text', 'response_type', 'expected', 'weight', 'sequence', 'mandatory']
        read_only_fields = ['id', 'checklist']


class ChecklistListSerializer(serializers.ModelSerializer):
    items_count = serializers.IntegerField(source='items.count', read_only=True)

    class Meta:
        model = Checklist
        fields = ['id', 'name', 'checklist_kind', 'category', 'is_template', 'items_count', 'company', 'created_at']


class ChecklistDetailSerializer(serializers.ModelSerializer):
    items = ChecklistItemSerializer(many=True, read_only=True)

    class Meta:
        model = Checklist
        fields = ['id', 'company', 'name', 'checklist_kind', 'category', 'is_template', 'items',
                  'created_by', 'created_at', 'updated_at']


class ChecklistWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Checklist
        fields = ['name', 'checklist_kind', 'category', 'is_template']


# ----------------- ChecklistRun / ChecklistResult -----------------
class ChecklistResultSerializer(serializers.ModelSerializer):
    item_text = serializers.CharField(source='item.text', read_only=True)

    class Meta:
        model = ChecklistResult
        fields = ['id', 'run', 'item', 'item_text', 'response', 'passed', 'comment', 'evidence_ref']
        read_only_fields = ['id', 'run']


class ChecklistRunListSerializer(serializers.ModelSerializer):
    checklist_name = serializers.CharField(source='checklist.name', read_only=True)
    run_by_name = serializers.CharField(source='run_by.employee_full_name', read_only=True)

    class Meta:
        model = ChecklistRun
        fields = ['id', 'checklist', 'checklist_name', 'result', 'score', 'run_by', 'run_by_name',
                  'run_at', 'company']


class ChecklistRunDetailSerializer(serializers.ModelSerializer):
    entity_type = serializers.CharField(source='content_type.model', read_only=True)
    results = ChecklistResultSerializer(many=True, read_only=True)

    class Meta:
        model = ChecklistRun
        fields = ['id', 'company', 'checklist', 'entity_type', 'content_type', 'object_id',
                  'run_by', 'run_at', 'result', 'score', 'notes', 'results']


# ----------------- NonConformanceReport -----------------
class NCRListSerializer(serializers.ModelSerializer):
    raised_by_name = serializers.CharField(source='raised_by.employee_full_name', read_only=True)

    class Meta:
        model = NonConformanceReport
        fields = ['id', 'ncr_ref', 'severity', 'disposition', 'status', 'raised_by', 'raised_by_name',
                  'cost_of_nonconformance', 'company', 'created_at']


class NCRDetailSerializer(serializers.ModelSerializer):
    entity_type = serializers.CharField(source='content_type.model', read_only=True)
    raised_by_name = serializers.CharField(source='raised_by.employee_full_name', read_only=True)
    can_edit = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta:
        model = NonConformanceReport
        fields = ['id', 'company', 'ncr_ref', 'entity_type', 'content_type', 'object_id', 'standard',
                  'severity', 'description', 'nonconformity_detail', 'disposition', 'status',
                  'raised_by', 'raised_by_name', 'rca', 'linked_defect', 'cost_of_nonconformance',
                  'created_by', 'created_at', 'updated_at', 'closed_by', 'closed_at',
                  'can_edit','can_submit',
                  'signatory_details', 'signatory_history',]
        
    def get_can_edit(self, obj):
        if obj.status not in ('closed', 'void'):
            return True
        return False
        
    def get_can_submit(self, obj):
        if obj.status not in ('open','under_review'):
            return True
        return False

    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)


class NCRWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = NonConformanceReport
        fields = ['standard', 'severity', 'description', 'nonconformity_detail',
                  'raised_by', 'rca', 'linked_defect', 'cost_of_nonconformance']


# ----------------- CAPA -----------------
class CAPAListSerializer(serializers.ModelSerializer):
    owner_name = serializers.CharField(source='owner.employee_full_name', read_only=True)

    class Meta:
        model = CorrectivePreventiveAction
        fields = ['id', 'capa_ref', 'action_kind', 'status', 'effectiveness_result', 'owner', 'owner_name',
                  'due_date', 'company', 'created_at']


class CAPADetailSerializer(serializers.ModelSerializer):
    source_type = serializers.CharField(source='content_type.model', read_only=True)
    owner_name = serializers.CharField(source='owner.employee_full_name', read_only=True)

    class Meta:
        model = CorrectivePreventiveAction
        fields = ['id', 'company', 'capa_ref', 'action_kind', 'source_type', 'content_type', 'object_id',
                  'description', 'root_cause_ref', 'owner', 'owner_name', 'due_date', 'status',
                  'effectiveness_check', 'effectiveness_result', 'verified_by', 'verified_at',
                  'created_by', 'created_at', 'updated_at']


class CAPAWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = CorrectivePreventiveAction
        fields = ['action_kind', 'description', 'root_cause_ref', 'owner', 'due_date', 'status']


# ----------------- AuditFinding -----------------
class AuditFindingListSerializer(serializers.ModelSerializer):
    owner_name = serializers.CharField(source='owner.employee_full_name', read_only=True)

    class Meta:
        model = AuditFinding
        fields = ['id', 'finding_ref', 'audit_title', 'finding_type', 'status', 'owner', 'owner_name',
                  'linked_capa', 'company', 'created_at']


class AuditFindingDetailSerializer(serializers.ModelSerializer):
    entity_type = serializers.CharField(source='content_type.model', read_only=True)
    owner_name = serializers.CharField(source='owner.employee_full_name', read_only=True)

    class Meta:
        model = AuditFinding
        fields = ['id', 'company', 'finding_ref', 'entity_type', 'content_type', 'object_id',
                  'audit_title', 'finding', 'finding_type', 'standard', 'status', 'owner', 'owner_name',
                  'linked_capa', 'created_by', 'created_at', 'updated_at']


class AuditFindingWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditFinding
        fields = ['audit_title', 'finding', 'finding_type', 'standard', 'status', 'owner', 'linked_capa']


# ----------------- QualityKPISnapshot -----------------
class QualityKPISnapshotSerializer(serializers.ModelSerializer):
    project_name = serializers.CharField(source='project.project_name', read_only=True)

    class Meta:
        model = QualityKPISnapshot
        fields = ['id', 'company', 'project', 'project_name', 'as_of_date',
                  'open_defects', 'critical_defects', 'ncr_count', 'defect_density',
                  'ncr_closure_rate', 'capa_closure_rate', 'first_pass_yield', 'rework_pct',
                  'inspection_pass_rate', 'cost_of_nonconformance', 'computed_at']
