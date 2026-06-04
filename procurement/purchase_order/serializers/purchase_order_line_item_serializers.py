from rest_framework import serializers

from procurement.purchase_order.models import PurchaseOrderLineItems


class POLineItemSerializer(serializers.ModelSerializer):
    """Serializer for PurchaseOrderLineItems."""

    item_name = serializers.CharField(source='item.name', read_only=True, allow_null=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True, allow_null=True)
    unit_name = serializers.CharField(source='order_unit.name', read_only=True, allow_null=True)
    unit_symbol = serializers.CharField(source='order_unit.symbol', read_only=True, allow_null=True)
    created_by_name = serializers.CharField(
        source='created_by.employee_full_name', read_only=True, allow_null=True
    )
    last_updated_by_name = serializers.CharField(
        source='last_updated_by.employee_full_name', read_only=True, allow_null=True
    )
    vat_code = serializers.CharField(source='vat_tax_code.code', read_only=True, allow_null=True)
    ait_code = serializers.CharField(source='ait_tax_code.code', read_only=True, allow_null=True)

    class Meta:
        model = PurchaseOrderLineItems
        fields = [
            'id',
            'purchase_order',
            'line_no',
            # item
            'item', 'item_name', 'item_sku',
            'description',
            # quantity & unit
            'ordered_quantity', 'order_unit', 'unit_name', 'unit_symbol',
            # pricing
            'unit_price',
            'vat_tax_code', 'vat_code',
            'value_added_tax_percentage', 'value_added_tax_amount',
            'ait_tax_code', 'ait_code',
            'advance_income_tax_percentage', 'advance_income_tax_amount',
            'discount_amount',
            'line_total',
            # fulfillment
            'received_quantity', 'billed_quantity',
            # traceability
            'tagged_requisition_line',
            'source_comparison_award',
            # audit
            'created_by', 'created_by_name',
            'created_at',
            'last_updated_by', 'last_updated_by_name',
            'last_updated_at',
        ]
        read_only_fields = [
            'id', 'line_no',
            'value_added_tax_amount', 'advance_income_tax_amount', 'line_total',
            'received_quantity', 'billed_quantity',
        ]
