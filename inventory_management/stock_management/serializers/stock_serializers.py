from rest_framework import serializers
from inventory_management.stock_management.models import InventoryStockLedger, WarehouseStockBalance


class WarehouseStockBalanceSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    item_category = serializers.CharField(source='item.sub_category.category.name', read_only=True)
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True)
    warehouse_code = serializers.CharField(source='warehouse.code', read_only=True)
    bin_code = serializers.CharField(source='bin.code', read_only=True, default=None)
    batch_number = serializers.CharField(source='batch.batch_number', read_only=True, default=None)
    available_to_promise = serializers.DecimalField(
        max_digits=18, decimal_places=3, read_only=True)

    class Meta:
        model = WarehouseStockBalance
        fields = [
            'id',
            'item', 'item_name', 'item_sku', 'item_category',
            'warehouse', 'warehouse_name', 'warehouse_code',
            'bin', 'bin_code', 'batch', 'batch_number',
            'stock_status',
            'quantity', 'reserved_quantity', 'available_to_promise',
            'total_value', 'average_unit_cost',
            'last_updated_at',
        ]


class InventoryStockLedgerSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True)
    movement_type_display = serializers.CharField(source='get_movement_type_display', read_only=True)
    grn_no = serializers.CharField(source='grn.grn_no', read_only=True, default=None)
    journal_doc_no = serializers.CharField(source='journal_entry.doc_no', read_only=True, default=None)
    # Source-document references so the ledger report can deep-link into the
    # originating document (GRN / issue / transfer / adjustment / opening stock).
    material_issue_no = serializers.CharField(source='material_issue.issue_no', read_only=True, default=None)
    stock_transfer_no = serializers.CharField(source='stock_transfer.transfer_no', read_only=True, default=None)
    stock_adjustment_no = serializers.CharField(source='stock_adjustment.adjustment_no', read_only=True, default=None)
    opening_stock_no = serializers.CharField(source='opening_stock.opening_no', read_only=True, default=None)

    class Meta:
        model = InventoryStockLedger
        fields = [
            'id',
            'movement_type', 'movement_type_display',
            'stock_status',
            'item', 'item_name', 'item_sku',
            'warehouse', 'warehouse_name',
            'date',
            'quantity_in', 'quantity_out',
            'unit_cost', 'total_cost',
            'running_quantity', 'running_value',
            'grn', 'grn_no',
            'material_issue', 'material_issue_no',
            'stock_transfer', 'stock_transfer_no',
            'stock_adjustment', 'stock_adjustment_no',
            'opening_stock', 'opening_stock_no',
            'journal_entry', 'journal_doc_no',
            'is_reversal', 'reversal_of',
            'created_at',
        ]
