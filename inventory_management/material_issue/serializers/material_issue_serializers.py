from decimal import Decimal

from rest_framework import serializers
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

from inventory_management.material_issue.models import (
    MaterialIssue, MaterialIssueLineItem, MaterialIssueLineSource,
    MaterialIssueStatus
)

_THREE = Decimal('0.001')


class MaterialIssueLineSourceSerializer(serializers.ModelSerializer):
    """One receipt's contribution to an issue line (the multi-receipt split)."""

    grn_no = serializers.CharField(source='grn_line.grn.grn_no', read_only=True, default=None)
    grn_line_no = serializers.IntegerField(source='grn_line.line_no', read_only=True, default=None)
    po_no = serializers.CharField(
        source='grn_line.po_line_item.purchase_order.po_no', read_only=True, default=None)
    basis_display = serializers.CharField(source='get_basis_display', read_only=True)

    class Meta:
        model = MaterialIssueLineSource
        fields = [
            'id', 'grn_line', 'grn_no', 'grn_line_no', 'po_no',
            'quantity', 'unit_cost', 'basis', 'basis_display',
        ]


class MaterialIssueLineSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    item_category = serializers.CharField(
        source='item.sub_category.category.name', read_only=True, default=None)
    item_sub_category = serializers.CharField(
        source='item.sub_category.name', read_only=True, default=None)
    base_uom_symbol = serializers.CharField(source='item.base_uom.symbol', read_only=True)
    entered_uom_symbol = serializers.CharField(source='entered_uom.symbol', read_only=True)
    bin_code = serializers.CharField(source='bin.code', read_only=True)
    batch_number = serializers.CharField(source='batch.batch_number', read_only=True)
    # Receipt provenance — where the consumed stock came from.
    grn_no = serializers.CharField(source='grn_line.grn.grn_no', read_only=True, default=None)
    grn_line_no = serializers.IntegerField(source='grn_line.line_no', read_only=True, default=None)
    po_no = serializers.CharField(
        source='purchase_order_line.purchase_order.po_no', read_only=True, default=None)
    source_link_basis_display = serializers.CharField(
        source='get_source_link_basis_display', read_only=True)
    sources = MaterialIssueLineSourceSerializer(many=True, read_only=True)
    # Before approval `unit_cost`/`total_cost` are 0 (costing is locked at approval from
    # the live weighted-average). These expose that same moving-average as a preview so a
    # draft line shows an expected value instead of a bare 0. Null once the line is costed.
    indicative_unit_cost = serializers.SerializerMethodField()
    indicative_total_cost = serializers.SerializerMethodField()

    class Meta:
        model = MaterialIssueLineItem
        fields = [
            'id', 'line_no', 'item', 'item_name', 'item_sku',
            'item_category', 'item_sub_category', 'requisition_line',
            'quantity', 'base_uom_symbol', 'entered_quantity', 'entered_uom', 'entered_uom_symbol',
            'bin', 'bin_code', 'batch', 'batch_number', 'serial_numbers',
            'unit_cost', 'total_cost', 'indicative_unit_cost', 'indicative_total_cost', 'remarks',
            'grn_line', 'grn_no', 'grn_line_no', 'purchase_order_line', 'po_no',
            'source_link_basis', 'source_link_basis_display', 'sources',
        ]

    def get_indicative_unit_cost(self, obj):
        # Once the line is costed at approval, the real unit_cost is authoritative.
        if obj.unit_cost and obj.unit_cost > 0:
            return None
        mv = (self.context.get('moving_avg') or {}).get(obj.item_id)
        return str(Decimal(mv).quantize(_THREE)) if mv is not None else None

    def get_indicative_total_cost(self, obj):
        unit = self.get_indicative_unit_cost(obj)
        if unit is None:
            return None
        return str((Decimal(unit) * (obj.quantity or Decimal('0'))).quantize(_THREE))


class MaterialIssueListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    warehouse_code = serializers.CharField(source='warehouse.code',read_only=True)
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    cost_center_name = serializers.CharField(source='cost_center.cost_center_name', read_only=True)
    requisition = serializers.CharField(source='requisition.requisition_no',read_only=True)
    # default=None keeps the key present when the FK is null — without it DRF drops the
    # field entirely and the column silently disappears from the row.
    purchase_order_no = serializers.CharField(
        source='purchase_order.po_no', read_only=True, default=None)
    source_grn_no = serializers.CharField(
        source='source_grn.grn_no', read_only=True, default=None)

    class Meta:
        model = MaterialIssue
        fields = [
            'id', 'issue_no', 'status', 'status_display', 'warehouse', 'warehouse_code','warehouse_name',
            'project', 'project_name', 'cost_center', 'cost_center_name', 'requisition',
            'purchase_order', 'purchase_order_no', 'source_grn', 'source_grn_no',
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
    # default=None keeps the key present when the FK is null — without it DRF drops the
    # field entirely and the column silently disappears from the row.
    purchase_order_no = serializers.CharField(
        source='purchase_order.po_no', read_only=True, default=None)
    source_grn_no = serializers.CharField(
        source='source_grn.grn_no', read_only=True, default=None)
    # Posted consumption voucher — surface the doc-no + status so the detail page can show
    # a recognizable voucher (not the raw entry UUID). default=None keeps the keys present.
    journal_doc_no = serializers.CharField(
        source='journal_entry.doc_no', read_only=True, default=None)
    journal_entry_status = serializers.CharField(
        source='journal_entry.status', read_only=True, default=None)


    class Meta:
        model = MaterialIssue
        fields = [
            'id', 'issue_no', 'company', 'status', 'status_display',
            'warehouse', 'warehouse_name', 'warehouse_code','project', 'project_name',
            'cost_center', 'cost_center_name', 'requisition','requisition_no',
            'purchase_order', 'purchase_order_no', 'source_grn', 'source_grn_no',
            'issue_date', 'issued_by', 'purpose',
            'approved_by', 'approved_at', 'rejected_by', 'rejected_at', 'rejection_reason',
            'journal_entry', 'journal_doc_no', 'journal_entry_status',
            'issue_value_base', 'is_reversed', 'reversal_of',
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
