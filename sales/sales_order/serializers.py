from rest_framework import serializers

from inventory_management.warehouse_management.models import Warehouse
from sales.common.serializers import (
    HEADER_DETAIL_FIELDS, HEADER_READ_FIELDS, HEADER_WRITE_FIELDS, LINE_READ_FIELDS, HeaderDetailMixin,
    HeaderReadMixin, LineInputSerializer, LineReadMixin, label,
)
from sales.sales_order.models import Fulfilment, SalesOrder, SalesOrderAdvance, SalesOrderLine


class SalesOrderLineSerializer(LineReadMixin, serializers.ModelSerializer):
    warehouse_name = serializers.SerializerMethodField()
    open_quantity = serializers.DecimalField(max_digits=18, decimal_places=3, read_only=True)
    uninvoiced_quantity = serializers.DecimalField(max_digits=18, decimal_places=3, read_only=True)
    call_off_remaining = serializers.SerializerMethodField()

    class Meta:
        model = SalesOrderLine
        fields = LINE_READ_FIELDS + [
            'warehouse', 'warehouse_name', 'fulfilment', 'requested_date', 'quotation_line', 'blanket_line',
            'reserved_quantity', 'delivered_quantity', 'invoiced_quantity', 'closed_quantity', 'open_quantity',
            'uninvoiced_quantity', 'call_off_remaining']

    def get_warehouse_name(self, obj):
        return label(obj.warehouse, 'name')

    def get_call_off_remaining(self, obj):
        """Blanket lines only: what call-offs may still draw."""
        from sales.sales_order.models import SalesOrderType
        from sales.sales_order.utils.sales_order_service import blanket_remaining
        if obj.sales_order.order_type != SalesOrderType.BLANKET:
            return None
        return f'{blanket_remaining(obj):.3f}'


class SalesOrderAdvanceSerializer(serializers.ModelSerializer):
    receipt_no = serializers.CharField(source='receipt.receipt_no', read_only=True)
    receipt_date = serializers.DateField(source='receipt.receipt_date', read_only=True)
    receipt_amount = serializers.DecimalField(source='receipt.amount', max_digits=18, decimal_places=3, read_only=True)

    class Meta:
        model = SalesOrderAdvance
        fields = ['id', 'receipt', 'receipt_no', 'receipt_date', 'receipt_amount', 'amount', 'adjusted_amount',
                  'linked_at']


class SalesOrderListSerializer(HeaderReadMixin, serializers.ModelSerializer):
    quotation_no = serializers.SerializerMethodField()

    class Meta:
        model = SalesOrder
        fields = HEADER_READ_FIELDS + ['order_no', 'order_type', 'quotation', 'quotation_no', 'blanket_order',
                                       'requested_date', 'valid_until', 'credit_status', 'amendment_no',
                                       'invoiced_amount']

    def get_quotation_no(self, obj):
        return obj.quotation.display_no if obj.quotation_id else None


class SalesOrderDetailSerializer(HeaderDetailMixin, SalesOrderListSerializer):
    lines = SalesOrderLineSerializer(many=True, read_only=True)
    advances = SalesOrderAdvanceSerializer(many=True, read_only=True)
    is_editable = serializers.BooleanField(read_only=True)
    warehouse_name = serializers.SerializerMethodField()
    blanket_order_no = serializers.SerializerMethodField()
    call_offs = serializers.SerializerMethodField()
    credit_released_by_name = serializers.SerializerMethodField()
    advance = serializers.SerializerMethodField()
    intercompany = serializers.SerializerMethodField()

    class Meta(SalesOrderListSerializer.Meta):
        fields = SalesOrderListSerializer.Meta.fields + HEADER_DETAIL_FIELDS + [
            'lines', 'advances', 'advance', 'is_editable', 'warehouse', 'warehouse_name', 'advance_percent',
            'blanket_order_no', 'call_offs', 'credit_message', 'credit_released_by_name', 'credit_released_at',
            'credit_release_reason', 'hold_reason', 'close_reason', 'cancel_reason', 'intercompany']

    def get_intercompany(self, obj):
        from accounting.intercompany.utils.intercompany_service import summary_for
        return summary_for(obj)

    def get_warehouse_name(self, obj):
        return label(obj.warehouse, 'name')

    def get_blanket_order_no(self, obj):
        return obj.blanket_order.order_no if obj.blanket_order_id else None

    def get_call_offs(self, obj):
        return list(obj.call_offs.order_by('-document_date').values('id', 'order_no', 'status', 'grand_total'))

    def get_credit_released_by_name(self, obj):
        return label(obj.credit_released_by, 'employee_full_name')

    def get_advance(self, obj):
        from sales.sales_order.utils.sales_order_service import advance_summary
        return advance_summary(obj)


class SalesOrderLineInputSerializer(LineInputSerializer):
    warehouse = serializers.PrimaryKeyRelatedField(queryset=Warehouse.objects.all(), required=False, allow_null=True)
    fulfilment = serializers.ChoiceField(choices=Fulfilment.choices, required=False, allow_null=True)
    requested_date = serializers.DateField(required=False, allow_null=True)


class SalesOrderWriteSerializer(serializers.ModelSerializer):
    lines = SalesOrderLineInputSerializer(many=True, required=False)

    class Meta:
        model = SalesOrder
        fields = HEADER_WRITE_FIELDS + ['order_type', 'warehouse', 'requested_date', 'valid_until',
                                        'advance_percent', 'lines']
        extra_kwargs = {'document_date': {'required': False}, 'customer': {'required': False}}
