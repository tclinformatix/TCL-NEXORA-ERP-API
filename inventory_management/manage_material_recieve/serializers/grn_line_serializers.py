import logging

from rest_framework import serializers
from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNoteLineItem, GoodsReceiptNoteStatus,
)

logger = logging.getLogger(__name__)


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
            'challan_quantity', 'received_quantity', 'accepted_quantity', 'rejected_quantity',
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
    cost_breakdown = serializers.SerializerMethodField()

    class Meta:
        model = GoodsReceiptNoteLineItem
        fields = [
            'id', 'line_no',
            'po_line_item', 'po_line_no',
            'requisition_line', 'requisition_line_no',
            'item_id', 'item_name', 'item_sku', 'item_category',
            'order_unit', 'unit_price', 'received_unit_cost',
            'po_ordered_quantity', 'po_received_quantity',
            'challan_quantity', 'received_quantity', 'accepted_quantity', 'rejected_quantity',
            'rejection_reason',
            'transport_cost', 'load_unload_cost',
            'remarks',
            'cost_breakdown',
            'created_at', 'last_updated_at',
        ]

    def get_cost_breakdown(self, obj):
        """
        How this line's stock value is built: PO goods − discount share ± item-cost adjustment
        shares (× PO rate) + third-party landed cost. The stored snapshot once approved; a live
        preview while the receipt can still change; None for legacy receipts and general items.
        """
        if not obj.po_line_item_id:
            return None
        if obj.cost_basis:
            snapshot = {f: getattr(obj, f) for f in (
                'po_goods_amount', 'po_discount_amount', 'item_cost_adjustment_amount',
                'other_adjustment_amount', 'cost_exchange_rate', 'landed_cost_base',
                'stock_unit_cost', 'stock_value_base', 'clearing_amount_base',
            )}
            snapshot['adjustment_breakdown'] = obj.adjustment_breakdown or []
            is_preview = False
        elif obj.grn.status in (GoodsReceiptNoteStatus.DRAFT, GoodsReceiptNoteStatus.PENDING_APPROVAL) \
                and (obj.received_quantity or 0) > 0:
            from procurement.purchase_order.utils.po_costing import grn_line_cost, po_cost_plan
            try:
                # One PO plan per response, not per line: a list shares this serializer context.
                plans = self.context.setdefault('_po_cost_plans', {}) if isinstance(self.context, dict) else {}
                po_id = obj.grn.purchase_order_id
                if po_id not in plans:
                    plans[po_id] = po_cost_plan(obj.grn.purchase_order)
                snapshot = grn_line_cost(obj, obj.grn, plan=plans[po_id])
            except Exception:
                logger.warning('GRN line %s: cost preview failed.', obj.pk, exc_info=True)
                return None
            is_preview = True
        else:
            return None

        def money(value):
            return None if value is None else f'{value:.3f}'

        return {
            'is_preview': is_preview,
            'po_goods_amount': money(snapshot['po_goods_amount']),
            'po_discount_amount': money(snapshot['po_discount_amount']),
            'item_cost_adjustment_amount': money(snapshot['item_cost_adjustment_amount']),
            'other_adjustment_amount': money(snapshot['other_adjustment_amount']),
            'cost_exchange_rate': None if snapshot['cost_exchange_rate'] is None else f"{snapshot['cost_exchange_rate']:.6f}",
            'landed_cost_base': money(snapshot['landed_cost_base']),
            'stock_unit_cost': money(snapshot['stock_unit_cost']),
            'stock_value_base': money(snapshot['stock_value_base']),
            'clearing_amount_base': money(snapshot['clearing_amount_base']),
            'adjustments': snapshot['adjustment_breakdown'],
        }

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
