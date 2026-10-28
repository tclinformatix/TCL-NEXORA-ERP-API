from rest_framework import serializers

from sales.common.serializers import (
    HEADER_DETAIL_FIELDS, HEADER_READ_FIELDS, HEADER_WRITE_FIELDS, LINE_READ_FIELDS, HeaderDetailMixin,
    HeaderReadMixin, LineInputSerializer, LineReadMixin,
)
from sales.quotation.models import Quotation, QuotationLine


class QuotationLineSerializer(LineReadMixin, serializers.ModelSerializer):
    remaining_quantity = serializers.DecimalField(max_digits=18, decimal_places=3, read_only=True)

    class Meta:
        model = QuotationLine
        fields = LINE_READ_FIELDS + ['ordered_quantity', 'remaining_quantity']


class QuotationListSerializer(HeaderReadMixin, serializers.ModelSerializer):
    display_no = serializers.CharField(read_only=True)
    is_expired = serializers.BooleanField(read_only=True)

    class Meta:
        model = Quotation
        fields = HEADER_READ_FIELDS + ['quotation_no', 'revision', 'display_no', 'valid_until', 'is_expired']


class QuotationDetailSerializer(HeaderDetailMixin, QuotationListSerializer):
    lines = QuotationLineSerializer(many=True, read_only=True)
    is_editable = serializers.BooleanField(read_only=True)
    revisions = serializers.SerializerMethodField()
    sales_orders = serializers.SerializerMethodField()

    class Meta(QuotationListSerializer.Meta):
        fields = QuotationListSerializer.Meta.fields + HEADER_DETAIL_FIELDS + [
            'lines', 'is_editable', 'revision_of', 'revisions', 'lost_reason', 'lost_remarks', 'lost_at',
            'sales_orders']

    def get_revisions(self, obj):
        return list(Quotation.objects.filter(company=obj.company, quotation_no=obj.quotation_no)
                    .order_by('-revision').values('id', 'revision', 'status', 'document_date', 'grand_total'))

    def get_sales_orders(self, obj):
        from sales.sales_order.models import SalesOrder
        return list(SalesOrder.objects.filter(quotation=obj).order_by('-document_date')
                    .values('id', 'order_no', 'status', 'document_date', 'grand_total'))


class QuotationWriteSerializer(serializers.ModelSerializer):
    lines = LineInputSerializer(many=True, required=False)

    class Meta:
        model = Quotation
        fields = HEADER_WRITE_FIELDS + ['valid_until', 'lines']
        extra_kwargs = {'document_date': {'required': False}, 'valid_until': {'required': False, 'allow_null': True}}
