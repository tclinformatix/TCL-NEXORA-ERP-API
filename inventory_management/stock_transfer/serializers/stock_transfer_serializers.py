from rest_framework import serializers
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

from inventory_management.stock_transfer.models import (
    StockTransfer, StockTransferLineItem,StockTransferStatus
)


class StockTransferLineSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    base_uom_symbol = serializers.CharField(source='item.base_uom.symbol', read_only=True)
    entered_uom_symbol = serializers.CharField(source='entered_uom.symbol', read_only=True)
    source_bin_code = serializers.CharField(source='source_bin.code', read_only=True)
    destination_bin_code = serializers.CharField(source='destination_bin.code', read_only=True)
    batch_number = serializers.CharField(source='batch.batch_number', read_only=True)
    # Receipt provenance — the GRN this line's stock traces back to (dominant receipt), or
    # null when the moved stock was commingled weighted-average (untraceable, never guessed).
    grn_no = serializers.CharField(source='grn_line.grn.grn_no', read_only=True, default=None)
    grn_id = serializers.CharField(source='grn_line.grn.id', read_only=True, default=None)
    source_link_basis_display = serializers.CharField(
        source='get_source_link_basis_display', read_only=True, default=None)
    # Demand fulfilment: the requisition line this transfer line delivers against.
    requisition_line_no = serializers.IntegerField(
        source='requisition_line.line_no', read_only=True, default=None)

    class Meta:
        model = StockTransferLineItem
        fields = [
            'id', 'line_no', 'item', 'item_name', 'item_sku',
            'quantity', 'base_uom_symbol', 'entered_quantity', 'entered_uom', 'entered_uom_symbol',
            'source_bin', 'source_bin_code', 'destination_bin', 'destination_bin_code',
            'batch', 'batch_number', 'unit_cost', 'total_cost', 'remarks',
            'grn_line', 'grn_no', 'grn_id', 'source_link_basis', 'source_link_basis_display',
            'requisition_line', 'requisition_line_no',
        ]


class StockTransferListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    source_warehouse_name = serializers.CharField(source='source_warehouse.name', read_only=True)
    destination_warehouse_name = serializers.CharField(source='destination_warehouse.name', read_only=True)

    class Meta:
        model = StockTransfer
        fields = [
            'id', 'transfer_no', 'status', 'status_display',
            'source_warehouse', 'source_warehouse_name',
            'destination_warehouse', 'destination_warehouse_name',
            'transfer_date', 'transfer_value_base', 'is_reversed', 'created_at',
        ]


class StockTransferDetailSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    source_warehouse_name = serializers.CharField(source='source_warehouse.name', read_only=True)
    destination_warehouse_name = serializers.CharField(source='destination_warehouse.name', read_only=True)
    source_warehouse_code = serializers.CharField(source='source_warehouse.code',read_only=True)
    destination_warehouse_code = serializers.CharField(source='destination_warehouse.code',read_only=True)
    can_submit = serializers.SerializerMethodField()
    can_reverse = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    created_by = serializers.SerializerMethodField()
    updated_by = serializers.SerializerMethodField()
    transferred_by = serializers.SerializerMethodField()
    # Auto-posted warehouse-reclassification voucher (Dr Inventory·dest / Cr Inventory·source).
    journal_doc_no = serializers.CharField(
        source='journal_entry.doc_no', read_only=True, default=None)
    journal_entry_status = serializers.CharField(
        source='journal_entry.status', read_only=True, default=None)
    # Demand governance: the requisition this transfer fulfils (if any).
    requisition_no = serializers.CharField(
        source='requisition.requisition_no', read_only=True, default=None)

    class Meta:
        model = StockTransfer
        fields = [
            'id', 'transfer_no', 'company', 'status', 'status_display',
            'source_warehouse', 'source_warehouse_name',
            'destination_warehouse', 'destination_warehouse_name',
            'source_warehouse_code','destination_warehouse_code',
            'transfer_date', 'transferred_by', 'reason',
            'approved_by', 'approved_at', 'rejected_by', 'rejected_at', 'rejection_reason',
            'transfer_value_base', 'journal_entry', 'journal_doc_no', 'journal_entry_status',
            'requisition', 'requisition_no',
            'is_reversed', 'reversal_of',
            'remarks','created_by', 'updated_by',
            'can_submit','can_reverse',
            'signatory_details','signatory_history'
        ]

    def get_transferred_by(self,obj):
        return {
            'transferred_by_name':obj.transferred_by.employee_full_name,
            'transferred_by_employee_id':obj.transferred_by.employee_id
        }
    
    def get_created_by(self,obj):
        return {
            'created_at':obj.created_at,
            'created_by_name':obj.created_by.employee_full_name,
            'created_by_employee_id':obj.created_by.employee_id
        }
    
    def get_updated_by(self,obj):
        return {
            'updated_at':obj.last_updated_at,
            'updated_by_name':obj.last_updated_by.employee_full_name,
            'updated_by_employee_id':obj.last_updated_by.employee_id
        }

    def get_can_reverse(self,obj):
        if obj.status ==  StockTransferStatus.APPROVED:
            return True
        return False

    def get_can_submit(self,obj):
        if obj.status ==  StockTransferStatus.DRAFT:
            return True
        return False

    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)
