from rest_framework import serializers
from inventory_management.manage_material_recieve.models import GoodsReceiptNoteLineItem


def _resolved_item(obj):
    """The Item a GRN line receives — via po_line_item (PO receipt) or item (general receipt)."""
    if obj.po_line_item_id:
        return obj.po_line_item.item
    return obj.item if obj.item_id else None


class GRNLineListSerializer(serializers.ModelSerializer):
    item_name = serializers.SerializerMethodField()
    item_sku = serializers.SerializerMethodField()
    order_unit = serializers.SerializerMethodField()
    unit_price = serializers.SerializerMethodField()
    po_line_no = serializers.IntegerField(source='po_line_item.line_no', read_only=True, default=None)

    class Meta:
        model = GoodsReceiptNoteLineItem
        fields = [
            'id', 'line_no',
            'po_line_item', 'po_line_no',
            'requisition_line', 'item',
            'item_name', 'item_sku', 'order_unit', 'unit_price', 'received_unit_cost',
            'received_quantity', 'accepted_quantity', 'rejected_quantity',
            'rejection_reason',
            'transport_cost', 'load_unload_cost',
            'remarks',
        ]

    def get_item_name(self, obj):
        return getattr(_resolved_item(obj), 'name', None)

    def get_item_sku(self, obj):
        return getattr(_resolved_item(obj), 'sku', None)

    def get_order_unit(self, obj):
        if obj.po_line_item_id and obj.po_line_item.order_unit_id:
            return obj.po_line_item.order_unit.symbol
        # General-items receipts run in the item base unit.
        item = _resolved_item(obj)
        return getattr(getattr(item, 'base_uom', None), 'symbol', None)

    def get_unit_price(self, obj):
        if obj.po_line_item_id:
            return obj.po_line_item.unit_price
        return obj.received_unit_cost


class GRNLineDetailSerializer(serializers.ModelSerializer):
    item_id = serializers.SerializerMethodField()
    item_name = serializers.SerializerMethodField()
    item_sku = serializers.SerializerMethodField()
    item_category = serializers.SerializerMethodField()
    order_unit = serializers.SerializerMethodField()
    unit_price = serializers.SerializerMethodField()
    po_ordered_quantity = serializers.DecimalField(
        source='po_line_item.ordered_quantity', max_digits=18, decimal_places=3,
        read_only=True, default=None,
    )
    po_received_quantity = serializers.DecimalField(
        source='po_line_item.received_quantity', max_digits=18, decimal_places=3,
        read_only=True, default=None,
    )
    po_line_no = serializers.IntegerField(source='po_line_item.line_no', read_only=True, default=None)
    requisition_line_no = serializers.IntegerField(source='requisition_line.line_no', read_only=True, default=None)

    class Meta:
        model = GoodsReceiptNoteLineItem
        fields = [
            'id', 'line_no',
            'po_line_item', 'po_line_no',
            'requisition_line', 'requisition_line_no',
            'item_id', 'item_name', 'item_sku', 'item_category',
            'order_unit', 'unit_price', 'received_unit_cost',
            'po_ordered_quantity', 'po_received_quantity',
            'received_quantity', 'accepted_quantity', 'rejected_quantity',
            'rejection_reason',
            'transport_cost', 'load_unload_cost',
            'remarks',
            'created_at', 'last_updated_at',
        ]

    def get_item_id(self, obj):
        item = _resolved_item(obj)
        return str(item.id) if item else None

    def get_item_name(self, obj):
        return getattr(_resolved_item(obj), 'name', None)

    def get_item_sku(self, obj):
        return getattr(_resolved_item(obj), 'sku', None)

    def get_item_category(self, obj):
        item = _resolved_item(obj)
        if not item:
            return None
        try:
            category = item.sub_category.category.name
            sub_category = item.sub_category.name
        except AttributeError:
            return None
        return ' / '.join(p for p in (category, sub_category) if p) or None

    def get_order_unit(self, obj):
        if obj.po_line_item_id and obj.po_line_item.order_unit_id:
            return obj.po_line_item.order_unit.symbol
        item = _resolved_item(obj)
        return getattr(getattr(item, 'base_uom', None), 'symbol', None)

    def get_unit_price(self, obj):
        if obj.po_line_item_id:
            return obj.po_line_item.unit_price
        return obj.received_unit_cost
