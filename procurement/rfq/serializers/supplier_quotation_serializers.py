from rest_framework import serializers

from procurement.quotation.models import SupplierQuotation,SupplierQuotationStatus
from .supplier_quotation_line_item_serializers import SupplierQuotationLineItemSerializer


class SupplierQuotationListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for SQ list views."""

    status_display = serializers.CharField(source='get_quotation_status_display', read_only=True)
    supplier_name = serializers.CharField(
        source='supplier.supplier_name', read_only=True, allow_null=True
    )
    supplier_code = serializers.CharField(
        source='supplier.supplier_code', read_only=True, allow_null=True
    )
    rfq_no = serializers.CharField(source='rfq.rfq_no', read_only=True)
    created_by_name = serializers.CharField(
        source='created_by.employee_full_name', read_only=True, allow_null=True
    )
    submitted_by_name = serializers.CharField(
        source='submitted_by.employee_full_name', read_only=True, allow_null=True
    )
    line_items_count = serializers.SerializerMethodField()

    class Meta:
        model = SupplierQuotation
        fields = [
            'id',
            'quotation_no',
            'rfq', 'rfq_no',
            'supplier', 'supplier_name', 'supplier_code',
            'quotation_status', 'status_display',
            # financials
            'subtotal',
            'value_added_tax_amount',
            'advance_income_tax_amount',
            'discount_amount',
            'grand_total',
            # dates
            'quotation_date',
            'validity_date',
            'proposed_delivery_date',
            # counts
            'line_items_count',
            # submission
            'submitted_at', 'submitted_by', 'submitted_by_name',
            # audit
            'created_by', 'created_by_name',
            'created_at',
            'last_updated_at',
        ]

    def get_line_items_count(self, obj):
        return obj.line_items.count()


class SupplierQuotationDetailSerializer(SupplierQuotationListSerializer):
    """Full SQ detail — extends list with nested line items and additional fields."""

    line_items = SupplierQuotationLineItemSerializer(many=True, read_only=True)
    last_updated_by_name = serializers.CharField(
        source='last_updated_by.employee_full_name', read_only=True, allow_null=True
    )
    terms_and_conditions_id = serializers.IntegerField(
        read_only=True, allow_null=True
    )
    quotation_currency_code = serializers.CharField(
        source='quotation_currency.currency_code', read_only=True, allow_null=True
    )
    can_submit = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()

    class Meta(SupplierQuotationListSerializer.Meta):
        fields = SupplierQuotationListSerializer.Meta.fields + [
            'exchange_rate',
            'quotation_currency', 'quotation_currency_code',
            'delivery_terms',
            'payment_terms',
            'value_added_tax_percentage',
            'advance_income_tax_percentage',
            'terms_and_conditions_id',
            'notes',
            'line_items',
            'last_updated_by', 'last_updated_by_name',
            'can_submit','can_cancel',
            'can_edit'
        ]

    def get_can_edit(self,obj):
        if obj.quotation_status in [SupplierQuotationStatus.PENDING, SupplierQuotationStatus.VIEWED]:
             return True
        return False

    def get_can_submit(self,obj):
        if obj.quotation_status in [SupplierQuotationStatus.PENDING, SupplierQuotationStatus.VIEWED]:
            return True
        return False
    
    def get_can_cancel(self,obj):
        if obj.quotation_status == SupplierQuotationStatus.CANCELLED:
            return True
        return False