from rest_framework import serializers

from production.mrp.models import MrpLine, MrpRun


class MrpRunSerializer(serializers.ModelSerializer):
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True, default=None)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    created_by_name = serializers.CharField(source='created_by.employee_full_name', read_only=True, default=None)

    class Meta:
        model = MrpRun
        fields = ['id', 'company', 'run_no', 'as_of', 'horizon_date', 'warehouse', 'warehouse_name',
                  'include_reorder_level', 'status', 'status_display', 'line_count', 'produce_count',
                  'purchase_count', 'notes', 'remarks', 'created_at', 'created_by_name']


class MrpLineSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    uom_symbol = serializers.CharField(source='item.base_uom.symbol', read_only=True)
    action_display = serializers.CharField(source='get_action_display', read_only=True)
    bom_code = serializers.SerializerMethodField()
    sales_order = serializers.SerializerMethodField()
    production_order_no = serializers.CharField(source='production_order.order_no', read_only=True, default=None)
    requisition_no = serializers.CharField(source='requisition.requisition_no', read_only=True, default=None)
    is_actioned = serializers.BooleanField(read_only=True)

    class Meta:
        model = MrpLine
        fields = ['id', 'item', 'item_name', 'item_sku', 'uom_symbol', 'low_level_code', 'is_producible', 'bom',
                  'bom_code', 'gross_demand', 'available', 'scheduled_receipts', 'net_shortage',
                  'suggested_quantity', 'action', 'action_display', 'need_by', 'lead_time_days', 'order_by',
                  'demand_detail', 'supply_detail', 'sales_order_line', 'sales_order', 'production_order',
                  'production_order_no', 'requisition', 'requisition_no', 'is_actioned']

    def get_bom_code(self, obj):
        return f'{obj.bom.code} v{obj.bom.version}' if obj.bom_id else None

    def get_sales_order(self, obj):
        line = obj.sales_order_line
        return {'id': str(line.sales_order_id), 'order_no': line.sales_order.order_no} if line else None
