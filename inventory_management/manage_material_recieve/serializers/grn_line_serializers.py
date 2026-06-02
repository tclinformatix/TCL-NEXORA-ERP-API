from rest_framework import serializers
from inventory_management.manage_material_recieve.models import GoodsReceiptNoteLineItem


class GRNLineListSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='po_line_item.item.name', read_only=True)
    item_sku = serializers.CharField(source='po_line_item.item.sku', read_only=True)
    order_unit = serializers.CharField(source='po_line_item.order_unit.symbol', read_only=True)
    unit_price = serializers.DecimalField(
        source='po_line_item.unit_price', max_digits=18, decimal_places=6, read_only=True
    )
    po_line_no = serializers.IntegerField(source='po_line_item.line_no', read_only=True)

    class Meta:
        model = GoodsReceiptNoteLineItem
        fields = [
            'id', 'line_no',
            'po_line_item', 'po_line_no',
            'item_name', 'item_sku', 'order_unit', 'unit_price',
            'received_quantity', 'accepted_quantity', 'rejected_quantity',
            'rejection_reason',
            'transport_cost', 'load_unload_cost',
            'remarks',
        ]


class GRNLineDetailSerializer(serializers.ModelSerializer):
    item_id = serializers.UUIDField(source='po_line_item.item.id', read_only=True)
    item_name = serializers.CharField(source='po_line_item.item.name', read_only=True)
    item_sku = serializers.CharField(source='po_line_item.item.sku', read_only=True)
    item_category = serializers.CharField(
        source='po_line_item.item.sub_category.category.name', read_only=True
    )
    order_unit = serializers.CharField(source='po_line_item.order_unit.symbol', read_only=True)
    unit_price = serializers.DecimalField(
        source='po_line_item.unit_price', max_digits=18, decimal_places=6, read_only=True
    )
    po_ordered_quantity = serializers.DecimalField(
        source='po_line_item.ordered_quantity', max_digits=18, decimal_places=3, read_only=True
    )
    po_received_quantity = serializers.DecimalField(
        source='po_line_item.received_quantity', max_digits=18, decimal_places=3, read_only=True
    )
    po_line_no = serializers.IntegerField(source='po_line_item.line_no', read_only=True)

    class Meta:
        model = GoodsReceiptNoteLineItem
        fields = [
            'id', 'line_no',
            'po_line_item', 'po_line_no',
            'item_id', 'item_name', 'item_sku', 'item_category',
            'order_unit', 'unit_price',
            'po_ordered_quantity', 'po_received_quantity',
            'received_quantity', 'accepted_quantity', 'rejected_quantity',
            'rejection_reason',
            'transport_cost', 'load_unload_cost',
            'remarks',
            'created_at', 'last_updated_at',
        ]
