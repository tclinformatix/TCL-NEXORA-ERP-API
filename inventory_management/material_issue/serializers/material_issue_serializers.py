from rest_framework import serializers
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

from inventory_management.material_issue.models import (
    MaterialIssue, MaterialIssueLineItem,
    MaterialIssueStatus
)


class MaterialIssueLineSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    base_uom_symbol = serializers.CharField(source='item.base_uom.symbol', read_only=True)
    entered_uom_symbol = serializers.CharField(source='entered_uom.symbol', read_only=True)
    bin_code = serializers.CharField(source='bin.code', read_only=True)
    batch_number = serializers.CharField(source='batch.batch_number', read_only=True)

    class Meta:
        model = MaterialIssueLineItem
        fields = [
            'id', 'line_no', 'item', 'item_name', 'item_sku', 'requisition_line',
            'quantity', 'base_uom_symbol', 'entered_quantity', 'entered_uom', 'entered_uom_symbol',
            'bin', 'bin_code', 'batch', 'batch_number', 'serial_numbers',
            'unit_cost', 'total_cost', 'remarks',
        ]


class MaterialIssueListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    warehouse_code = serializers.CharField(source='warehouse.code',read_only=True)
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    cost_center_name = serializers.CharField(source='cost_center.cost_center_name', read_only=True)
    requisition = serializers.CharField(source='requisition.requisition_no',read_only=True)

    class Meta:
        model = MaterialIssue
        fields = [
            'id', 'issue_no', 'status', 'status_display', 'warehouse', 'warehouse_code','warehouse_name',
            'project', 'project_name', 'cost_center', 'cost_center_name', 'requisition',
            'issue_date', 'issue_value_base', 'is_reversed', 'created_at',
        ]


class MaterialIssueDetailSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True)
    warehouse_code = serializers.CharField(source='warehouse.code',read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    cost_center_name = serializers.CharField(source='cost_center.cost_center_name', read_only=True)
    can_submit = serializers.SerializerMethodField()
    can_reverse = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    requisition_no = serializers.SerializerMethodField()


    class Meta:
        model = MaterialIssue
        fields = [
            'id', 'issue_no', 'company', 'status', 'status_display',
            'warehouse', 'warehouse_name', 'warehouse_code','project', 'project_name',
            'cost_center', 'cost_center_name', 'requisition','requisition_no',
            'issue_date', 'issued_by', 'purpose',
            'approved_by', 'approved_at', 'rejected_by', 'rejected_at', 'rejection_reason',
            'journal_entry', 'issue_value_base', 'is_reversed', 'reversal_of',
            'remarks', 'created_at', 'created_by', 'last_updated_at', 'last_updated_by',
            'can_submit','can_reverse',
            'signatory_details','signatory_history'
        ]
    
    def get_requisition_no(self,obj):
        if obj.requisition:
            return obj.requisition.requisition_no
        return None

    def get_can_reverse(self,obj):
        if obj.status ==  MaterialIssueStatus.APPROVED:
            return True
        return False

    def get_can_submit(self,obj):
        if obj.status ==  MaterialIssueStatus.DRAFT:
            return True
        return False

    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)
