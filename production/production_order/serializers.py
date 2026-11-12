from rest_framework import serializers

from production.production_order.models import (
    ProductionOrder, ProductionOrderComponent, ProductionOrderOperation, ProductionOrderOutput,
)


def _name(obj, attr='name'):
    return getattr(obj, attr, None) if obj is not None else None


class SignatoryMixin:
    def _signatory(self, obj, method):
        from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
        request = self.context.get('request')
        return getattr(ERPSignatoryApprovalUtils, method)(request, obj) if request else {}

    def get_signatory_details(self, obj):
        return self._signatory(obj, 'get_signatory_details')

    def get_signatory_history(self, obj):
        return self._signatory(obj, 'get_signatory_history')


class ComponentSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    uom_symbol = serializers.CharField(source='item.base_uom.symbol', read_only=True)
    is_batch_tracked = serializers.BooleanField(source='item.is_batch_tracked', read_only=True)
    is_serial_tracked = serializers.BooleanField(source='item.is_serial_tracked', read_only=True)
    outstanding_quantity = serializers.DecimalField(max_digits=18, decimal_places=3, read_only=True)

    class Meta:
        model = ProductionOrderComponent
        fields = ['id', 'item', 'item_name', 'item_sku', 'uom_symbol', 'required_quantity', 'issue_method',
                  'operation_sequence', 'std_unit_cost', 'reserved_quantity', 'issued_quantity', 'issued_value',
                  'outstanding_quantity', 'is_batch_tracked', 'is_serial_tracked']


class OperationSerializer(serializers.ModelSerializer):
    work_center_name = serializers.CharField(source='work_center.name', read_only=True)
    work_center_code = serializers.CharField(source='work_center.code', read_only=True)
    std_total = serializers.DecimalField(max_digits=18, decimal_places=6, read_only=True)
    absorbed_total = serializers.DecimalField(max_digits=18, decimal_places=6, read_only=True)

    class Meta:
        model = ProductionOrderOperation
        fields = ['id', 'sequence', 'name', 'work_center', 'work_center_name', 'work_center_code', 'setup_hours',
                  'run_hours_per_unit', 'planned_hours', 'is_milestone', 'std_labour', 'std_machine', 'std_overhead',
                  'std_total', 'actual_labour_hours', 'actual_machine_hours', 'output_quantity', 'absorbed_labour',
                  'absorbed_machine', 'absorbed_overhead', 'absorbed_total']


class OutputSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    uom_symbol = serializers.CharField(source='item.base_uom.symbol', read_only=True)
    is_batch_tracked = serializers.BooleanField(source='item.is_batch_tracked', read_only=True)
    is_serial_tracked = serializers.BooleanField(source='item.is_serial_tracked', read_only=True)

    class Meta:
        model = ProductionOrderOutput
        fields = ['id', 'item', 'item_name', 'item_sku', 'uom_symbol', 'role', 'planned_quantity',
                  'cost_share_percent', 'std_unit_value', 'received_quantity', 'received_value',
                  'is_batch_tracked', 'is_serial_tracked']


class OrderListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    uom_symbol = serializers.CharField(source='item.base_uom.symbol', read_only=True)
    bom_code = serializers.CharField(source='bom.code', read_only=True)
    bom_version = serializers.IntegerField(source='bom.version', read_only=True)
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True)
    sales_order_no = serializers.SerializerMethodField()

    class Meta:
        model = ProductionOrder
        fields = ['id', 'company', 'company_name', 'order_no', 'item', 'item_name', 'item_sku', 'uom_symbol',
                  'bom', 'bom_code', 'bom_version', 'quantity', 'received_quantity', 'warehouse', 'warehouse_name',
                  'source', 'sales_order_no', 'planned_start', 'planned_end', 'status', 'std_unit_cost',
                  'created_at', 'last_updated_at']

    def get_sales_order_no(self, obj):
        line = obj.sales_order_line
        return line.sales_order.order_no if line else None


class OrderDetailSerializer(SignatoryMixin, OrderListSerializer):
    routing_code = serializers.SerializerMethodField()
    cost_center_name = serializers.CharField(source='cost_center.cost_center_name', read_only=True)
    project_name = serializers.SerializerMethodField()
    sales_order_id = serializers.SerializerMethodField()
    components = ComponentSerializer(many=True, read_only=True)
    operations = OperationSerializer(many=True, read_only=True)
    outputs = OutputSerializer(many=True, read_only=True)
    std_conversion = serializers.DecimalField(max_digits=18, decimal_places=6, read_only=True)
    is_editable = serializers.BooleanField(read_only=True)
    created_by_name = serializers.SerializerMethodField()
    approved_by_name = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta(OrderListSerializer.Meta):
        fields = OrderListSerializer.Meta.fields + [
            'routing', 'routing_code', 'cost_center', 'cost_center_name', 'project', 'project_name',
            'sales_order_line', 'sales_order_id', 'remarks', 'released_at', 'standard_date', 'std_material',
            'std_labour', 'std_machine', 'std_overhead', 'std_conversion', 'std_recovery', 'std_batch_cost',
            'main_cost_share', 'completed_at', 'closed_at', 'cancel_reason', 'rejection_reason', 'approved_at',
            'components', 'operations', 'outputs', 'is_editable', 'created_by_name', 'approved_by_name',
            'signatory_details', 'signatory_history']

    def get_routing_code(self, obj):
        return _name(obj.routing, 'code')

    def get_project_name(self, obj):
        return _name(obj.project, 'project_name') or (str(obj.project) if obj.project_id else None)

    def get_sales_order_id(self, obj):
        return str(obj.sales_order_line.sales_order_id) if obj.sales_order_line_id else None

    def get_created_by_name(self, obj):
        return _name(obj.created_by, 'employee_full_name')

    def get_approved_by_name(self, obj):
        return _name(obj.approved_by, 'employee_full_name')


class OrderWriteSerializer(serializers.ModelSerializer):
    """Header fields only; the service checks company, BOM and defaults, and takes the snapshot."""

    class Meta:
        model = ProductionOrder
        fields = ['item', 'bom', 'quantity', 'warehouse', 'cost_center', 'planned_start', 'planned_end', 'remarks',
                  'source', 'project']
        # Blank BOM / store / cost center = the defaults the service fills in (BOM in force, first work center).
        extra_kwargs = {'bom': {'required': False, 'allow_null': True},
                        'warehouse': {'required': False, 'allow_null': True},
                        'cost_center': {'required': False, 'allow_null': True}, 'planned_start': {'required': False}}
