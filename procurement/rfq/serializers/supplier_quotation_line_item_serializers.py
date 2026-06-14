from rest_framework import serializers

from procurement.quotation.models import SupplierQuotationLineItems


class SupplierQuotationLineItemSerializer(serializers.ModelSerializer):
    """
    Serializer for SupplierQuotationLineItems.

    Exposes the RFQ line item details (item name, rfq line quantity)
    alongside the supplier's pricing figures.
    """

    # Item info resolved via rfq_line_item chain
    rfq_line_item_line_no = serializers.SerializerMethodField()
    item_id = serializers.SerializerMethodField()
    item_name = serializers.SerializerMethodField()
    item_sku = serializers.SerializerMethodField()
    quoted_unit = serializers.CharField(source='tagged_requisition_line.unit.symbol',read_only=True)
    line_sub_total = serializers.SerializerMethodField()

    # Effective quantity this line is priced against
    quoted_quantity = serializers.SerializerMethodField()

    class Meta:
        model = SupplierQuotationLineItems
        fields = [
            'id',
            'supplier_quotation',
            'line_no',
            # RFQ line reference
            'rfq_line_item',
            'rfq_line_item_line_no',
            # derived source FKs (for traceability)
            'tagged_requisition_line',
            'tagged_po_line',
            # item info
            'item_id',
            'item_name',
            'item_sku',
            # quantity
            'quoted_quantity',
            'quoted_unit',
            # pricing
            'unit_price',
            'line_sub_total',
            'value_added_tax_percentage',
            'value_added_tax_amount',
            'advance_income_tax_percentage',
            'advance_income_tax_amount',
            'discount_amount',
            'line_total',
            # notes
            'notes',
        ]
        read_only_fields = ['id', 'line_no', 'value_added_tax_amount',
                            'advance_income_tax_amount', 'line_total',
                            'tagged_requisition_line', 'tagged_po_line']
        
    def get_line_sub_total(self,obj):
        return obj.source_quantity * obj.unit_price

    def get_rfq_line_item_line_no(self, obj):
        if obj.rfq_line_item_id:
            return obj.rfq_line_item.line_no
        return None

    def get_item_id(self, obj):
        item = None
        if obj.rfq_line_item_id:
            item = obj.rfq_line_item.item
        elif obj.tagged_requisition_line_id:
            item = obj.tagged_requisition_line.requisition_item
        elif obj.tagged_po_line_id:
            item = obj.tagged_po_line.item
        return str(item.id) if item else None

    def get_item_name(self, obj):
        item = None
        if obj.rfq_line_item_id:
            item = obj.rfq_line_item.item
        elif obj.tagged_requisition_line_id:
            item = obj.tagged_requisition_line.requisition_item
        elif obj.tagged_po_line_id:
            item = obj.tagged_po_line.item
        return getattr(item, 'name', None) if item else None

    def get_item_sku(self, obj):
        item = None
        if obj.rfq_line_item_id:
            item = obj.rfq_line_item.item
        elif obj.tagged_requisition_line_id:
            item = obj.tagged_requisition_line.requisition_item
        elif obj.tagged_po_line_id:
            item = obj.tagged_po_line.item
        return getattr(item, 'sku', None) if item else None

    def get_quoted_quantity(self, obj):
        sq = obj.source_quantity
        return str(sq) if sq is not None else '0.000'
