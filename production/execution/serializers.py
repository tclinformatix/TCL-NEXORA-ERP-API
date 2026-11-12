from rest_framework import serializers

from production.execution.models import (
    OperationLog, ProductionIssue, ProductionIssueLine, ProductionReceipt, ProductionReceiptLine,
)
from production.production_order.serializers import SignatoryMixin


def _voucher(entry):
    return {'id': entry.pk, 'doc_no': entry.doc_no, 'status': entry.status} if entry else None


class IssueLineSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    uom_symbol = serializers.CharField(source='item.base_uom.symbol', read_only=True)
    batch_number = serializers.CharField(source='batch.batch_number', read_only=True, default=None)
    bin_code = serializers.CharField(source='bin.code', read_only=True, default=None)

    class Meta:
        model = ProductionIssueLine
        fields = ['id', 'component', 'item', 'item_name', 'item_sku', 'uom_symbol', 'quantity', 'bin', 'bin_code',
                  'batch', 'batch_number', 'serial_numbers', 'unit_cost', 'total_cost']


class IssueSerializer(serializers.ModelSerializer):
    order_no = serializers.CharField(source='order.order_no', read_only=True)
    order_item = serializers.CharField(source='order.item.name', read_only=True)
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True)
    receipt_no = serializers.CharField(source='receipt.receipt_no', read_only=True, default=None)
    voucher = serializers.SerializerMethodField()
    lines = IssueLineSerializer(many=True, read_only=True)

    class Meta:
        model = ProductionIssue
        fields = ['id', 'company', 'issue_no', 'order', 'order_no', 'order_item', 'kind', 'issue_date', 'warehouse',
                  'warehouse_name', 'status', 'receipt', 'receipt_no', 'total_value', 'voucher', 'posted_at',
                  'cancel_reason', 'remarks', 'created_at', 'lines']

    def get_voucher(self, obj):
        return _voucher(obj.journal_entry)


class LogSerializer(serializers.ModelSerializer):
    order_no = serializers.CharField(source='order.order_no', read_only=True)
    order_item = serializers.CharField(source='order.item.name', read_only=True)
    operation_sequence = serializers.IntegerField(source='operation.sequence', read_only=True)
    operation_name = serializers.CharField(source='operation.name', read_only=True)
    work_center_name = serializers.CharField(source='operation.work_center.name', read_only=True)
    total_amount = serializers.DecimalField(max_digits=18, decimal_places=6, read_only=True)
    voucher = serializers.SerializerMethodField()

    class Meta:
        model = OperationLog
        fields = ['id', 'company', 'log_no', 'order', 'order_no', 'order_item', 'operation', 'operation_sequence',
                  'operation_name', 'work_center_name', 'log_date', 'labour_hours', 'machine_hours',
                  'output_quantity', 'rate_basis', 'labour_amount', 'machine_amount', 'overhead_amount',
                  'total_amount', 'status', 'voucher', 'cancel_reason', 'remarks', 'created_at']

    def get_voucher(self, obj):
        return _voucher(obj.journal_entry)


class ReceiptLineSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    uom_symbol = serializers.CharField(source='item.base_uom.symbol', read_only=True)
    role = serializers.CharField(source='output.role', read_only=True)
    bin_code = serializers.CharField(source='bin.code', read_only=True, default=None)

    class Meta:
        model = ProductionReceiptLine
        fields = ['id', 'output', 'role', 'item', 'item_name', 'item_sku', 'uom_symbol', 'quantity', 'unit_value',
                  'total_value', 'bin', 'bin_code', 'batch_number', 'manufacture_date', 'expiry_date',
                  'serial_numbers', 'qc_state']


class ReceiptListSerializer(serializers.ModelSerializer):
    order_no = serializers.CharField(source='order.order_no', read_only=True)
    order_item = serializers.CharField(source='order.item.name', read_only=True)
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True)

    class Meta:
        model = ProductionReceipt
        fields = ['id', 'company', 'receipt_no', 'order', 'order_no', 'order_item', 'receipt_date', 'warehouse',
                  'warehouse_name', 'qc_required', 'status', 'total_value', 'posted_at', 'created_at']


class ReceiptDetailSerializer(SignatoryMixin, ReceiptListSerializer):
    lines = ReceiptLineSerializer(many=True, read_only=True)
    voucher = serializers.SerializerMethodField()
    backflush_issues = serializers.SerializerMethodField()
    is_editable = serializers.BooleanField(read_only=True)
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta(ReceiptListSerializer.Meta):
        fields = ReceiptListSerializer.Meta.fields + [
            'remarks', 'cancel_reason', 'rejection_reason', 'approved_at', 'lines', 'voucher', 'backflush_issues',
            'is_editable', 'signatory_details', 'signatory_history']

    def get_voucher(self, obj):
        return _voucher(obj.journal_entry)

    def get_backflush_issues(self, obj):
        return [{'id': str(i.pk), 'issue_no': i.issue_no, 'status': i.status, 'total_value': i.total_value}
                for i in obj.backflush_issues.all()]
