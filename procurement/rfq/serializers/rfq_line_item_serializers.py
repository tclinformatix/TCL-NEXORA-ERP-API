from rest_framework import serializers

from procurement.quotation.models import RFQLineItem


class RFQLineItemSerializer(serializers.ModelSerializer):
    """
    Serializer for RFQLineItem.

    item_name / item_sku are resolved from whichever source line is tagged
    (tagged_requisition_line → requisition_item, or tagged_po_line → item).
    source_quantity reflects the original source line quantity (before any override).
    """

    item_name = serializers.SerializerMethodField()
    item_sku = serializers.SerializerMethodField()
    item_id = serializers.SerializerMethodField()
    source_quantity = serializers.SerializerMethodField()

    # Human-readable source indicator
    source_type = serializers.SerializerMethodField()

    class Meta:
        model = RFQLineItem
        fields = [
            'id',
            'rfq',
            'line_no',
            # source references
            'tagged_requisition_line',
            'tagged_po_line',
            'source_type',
            # item info (resolved)
            'item_id',
            'item_name',
            'item_sku',
            # quantity
            'quantity',
            'source_quantity',
            # optional
            'description',
        ]
        read_only_fields = ['id', 'rfq', 'line_no']

    # ── Resolved item fields ───────────────────────────────────────────────────

    def get_item_id(self, obj):
        item = obj.item
        return str(item.id) if item else None

    def get_item_name(self, obj):
        item = obj.item
        return getattr(item, 'name', None) if item else None

    def get_item_sku(self, obj):
        item = obj.item
        return getattr(item, 'sku', None) if item else None

    def get_source_quantity(self, obj):
        sq = obj.source_quantity
        return str(sq) if sq is not None else '0.000'

    def get_source_type(self, obj):
        if obj.tagged_requisition_line_id:
            return 'REQUISITION'
        if obj.tagged_po_line_id:
            return 'PO'
        return None
