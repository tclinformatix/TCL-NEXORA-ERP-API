from rest_framework import serializers

from inventory_management.quality_control.models import (
    QCInspection, QCInspectionLine, QCChecklistResult,
    QCInspectionStatus
)
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

class QCChecklistResultSerializer(serializers.ModelSerializer):
    result_display = serializers.CharField(source='get_result_display', read_only=True)

    class Meta:
        model = QCChecklistResult
        fields = ['id', 'parameter', 'expected', 'actual', 'result', 'result_display']


class QCLineSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    disposition_display = serializers.CharField(source='get_disposition_display', read_only=True)
    grn_line_no = serializers.IntegerField(source='grn_line.line_no', read_only=True)
    checklist_results = QCChecklistResultSerializer(many=True, read_only=True)

    class Meta:
        model = QCInspectionLine
        fields = [
            'id', 'line_no',
            'grn_line', 'grn_line_no',
            'item', 'item_name', 'item_sku',
            'received_quantity', 'inspected_quantity',
            'accepted_quantity', 'rejected_quantity',
            'disposition', 'disposition_display',
            'defect_reason', 'price_adjustment', 'remarks',
            'checklist_results',
        ]


class QCListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    grn_no = serializers.CharField(source='grn.grn_no', read_only=True)
    supplier_name = serializers.CharField(source='grn.purchase_order.supplier.supplier_name', read_only=True, default=None)
    warehouse_name = serializers.CharField(source='grn.warehouse.name', read_only=True, default=None)
    inspected_by_name = serializers.CharField(source='inspected_by.employee_full_name', read_only=True, default=None)
    line_count = serializers.IntegerField(source='line_items.count', read_only=True)

    class Meta:
        model = QCInspection
        fields = [
            'id', 'qc_no', 'status', 'status_display', 'inspection_type',
            'grn', 'grn_no', 'supplier_name', 'warehouse_name',
            'inspected_by_name', 'line_count', 'created_at',
        ]


class QCDetailSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    inspection_type_display = serializers.CharField(source='get_inspection_type_display', read_only=True)
    grn_no = serializers.CharField(source='grn.grn_no', read_only=True)
    supplier_name = serializers.CharField(source='grn.purchase_order.supplier.supplier_name', read_only=True, default=None)
    warehouse_name = serializers.CharField(source='grn.warehouse.name', read_only=True, default=None)
    inspected_by_name = serializers.CharField(source='inspected_by.employee_full_name', read_only=True, default=None)
    approved_by_name = serializers.CharField(source='approved_by.employee_full_name', read_only=True, default=None)
    line_items = QCLineSerializer(many=True, read_only=True)

    can_submit = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta:
        model = QCInspection
        fields = [
            'id', 'qc_no', 'status', 'status_display',
            'inspection_type', 'inspection_type_display',
            'grn', 'grn_no', 'supplier_name', 'warehouse_name',
            'overall_remarks',
            'inspected_by', 'inspected_by_name', 'inspected_at',
            'approved_by', 'approved_by_name', 'approved_at',
            'rejected_by', 'rejected_at', 'rejection_reason',
            'created_at', 'last_updated_at',
            'line_items',
            'can_submit',
            'signatory_details','signatory_history'
        ]

    def get_can_submit(self,obj):
        if obj.status == QCInspectionStatus.DRAFT:
            return True
        return False

    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)
