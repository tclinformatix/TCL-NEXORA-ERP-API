from rest_framework import serializers
from inventory_management.manage_material_recieve.models import GoodsReceiptNote,GoodsReceiptNoteStatus
from inventory_management.manage_material_recieve.serializers.grn_line_serializers import GRNLineDetailSerializer
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from ..utils.grn_approval_service import GRNApprovalService

class GRNListSerializer(serializers.ModelSerializer):
    supplier_name = serializers.CharField(
        source='purchase_order.supplier.supplier_name', read_only=True, default=None
    )
    po_no = serializers.CharField(source='purchase_order.po_no', read_only=True, default=None)
    requisition_no = serializers.CharField(source='requisition.requisition_no', read_only=True, default=None)
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True)
    received_by_name = serializers.CharField(source='received_by.full_name', read_only=True, default=None)
    line_count = serializers.SerializerMethodField()

    class Meta:
        model = GoodsReceiptNote
        fields = [
            'id', 'grn_no', 'status', 'source_type',
            'purchase_order', 'po_no',
            'requisition', 'requisition_no',
            'supplier_name',
            'warehouse', 'warehouse_name',
            'challan_no', 'receive_date',
            'received_by_name',
            'total_transport_cost_base', 'total_load_unload_cost_base',
            'grn_value_base',
            'is_reversed',
            'line_count',
            'created_at',
        ]

    def get_line_count(self, obj):
        return obj.line_items.count()


class GRNDetailSerializer(serializers.ModelSerializer):
    supplier_name = serializers.CharField(
        source='purchase_order.supplier.supplier_name', read_only=True, default=None
    )
    supplier_id = serializers.UUIDField(
        source='purchase_order.supplier.id', read_only=True, default=None
    )
    po_no = serializers.CharField(source='purchase_order.po_no', read_only=True, default=None)
    requisition_no = serializers.CharField(source='requisition.requisition_no', read_only=True, default=None)
    requisition_project = serializers.CharField(source='requisition.project.project_code', read_only=True, default=None)
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True)
    warehouse_code = serializers.CharField(source='warehouse.code', read_only=True)

    received_by_name = serializers.CharField(source='received_by.full_name', read_only=True, default=None)
    inspected_by_name = serializers.CharField(source='inspected_by.full_name', read_only=True, default=None)
    approved_by_name = serializers.CharField(source='approved_by.full_name', read_only=True, default=None)
    rejected_by_name = serializers.CharField(source='rejected_by.full_name', read_only=True, default=None)
    created_by_name = serializers.CharField(source='created_by.full_name', read_only=True, default=None)

    journal_doc_no = serializers.CharField(
        source='journal_entry.doc_no', read_only=True, default=None
    )
    journal_entry_status = serializers.CharField(
        source='journal_entry.status', read_only=True, default=None
    )
    payable_status = serializers.CharField(
        source='purchase_payable.status', read_only=True, default=None
    )
    payable_total = serializers.DecimalField(
        source='purchase_payable.total_amount_base',
        max_digits=18, decimal_places=3, read_only=True, default=None,
    )
    reversal_of_grn_no = serializers.CharField(
        source='reversal_of.grn_no', read_only=True, default=None
    )

    line_items = GRNLineDetailSerializer(many=True, read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    can_submit = serializers.SerializerMethodField()
    can_reverse = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    po_requisition_detail = serializers.SerializerMethodField()
    # The PO's own charges/deductions, so whoever enters transport on the receipt can see what
    # the supplier already charges on the PO (entering it again would count it twice).
    po_adjustments = serializers.SerializerMethodField()

    class Meta:
        model = GoodsReceiptNote
        fields = [
            'id', 'grn_no', 'status', 'status_display', 'source_type',
            'purchase_order', 'po_no',
            'requisition', 'requisition_no', 'requisition_project',
            'po_requisition_detail',
            'supplier_id', 'supplier_name',
            'warehouse', 'warehouse_name', 'warehouse_code',
            'challan_no', 'receive_date',
            'transport_cost_currency', 'transport_cost_exchange_rate',
            'total_transport_cost', 'total_transport_cost_base',
            'total_load_unload_cost', 'total_load_unload_cost_base',
            'grn_value_base',
            'inspection_remarks', 'inspected_at',
            'approved_at', 'rejected_at', 'rejection_reason',
            'is_reversed', 'reversal_of', 'reversal_of_grn_no',
            'journal_entry', 'journal_doc_no', 'journal_entry_status',
            'purchase_payable', 'payable_status', 'payable_total',
            'remarks',
            'received_by_name', 'inspected_by_name',
            'approved_by_name', 'rejected_by_name', 'created_by_name',
            'created_at', 'last_updated_at',
            'line_items','can_submit','can_reverse','signatory_details','signatory_history',
            'po_adjustments',
        ]

    def get_po_requisition_detail(self, obj):
        return obj.get_po_requisition_detail()

    def get_po_adjustments(self, obj):
        if not obj.purchase_order_id:
            return []
        return [
            {'id': a.pk, 'name': a.name, 'direction': a.direction,
             'in_item_cost': a.in_item_cost, 'amount': f'{a.amount:.3f}'}
            for a in obj.purchase_order.adjustments.all()
        ]

    def get_can_reverse(self,obj):
        service = GRNApprovalService()
        try:
            service._validate_reversal_preconditions(obj)
            return True
        except Exception:
            return False

    def get_can_submit(self,obj):
        if obj.status == GoodsReceiptNoteStatus.DRAFT:
            return True
        return False

    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)
