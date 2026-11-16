from rest_framework import serializers

from inventory_management.warehouse_management.models import Warehouse
from sales.common.serializers import (
    HEADER_DETAIL_FIELDS, HEADER_READ_FIELDS, HEADER_WRITE_FIELDS, LINE_READ_FIELDS, HeaderDetailMixin,
    HeaderReadMixin, LineInputSerializer, LineReadMixin, label,
)
from sales.sales_invoice.models import SalesInvoice, SalesInvoiceLine


class SalesInvoiceLineSerializer(LineReadMixin, serializers.ModelSerializer):
    delivery_no = serializers.SerializerMethodField()
    order_no = serializers.SerializerMethodField()

    class Meta:
        model = SalesInvoiceLine
        fields = LINE_READ_FIELDS + ['sales_order_line', 'delivery_line', 'delivery_no', 'order_no',
                                     'service_start', 'service_end']

    def get_delivery_no(self, obj):
        return obj.delivery_line.delivery.delivery_no if obj.delivery_line_id else None

    def get_order_no(self, obj):
        return obj.sales_order_line.sales_order.order_no if obj.sales_order_line_id else None


class SalesInvoiceListSerializer(HeaderReadMixin, serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    source_display = serializers.CharField(source='get_source_display', read_only=True)
    payment_status_display = serializers.CharField(source='get_payment_status_display', read_only=True)
    order_no = serializers.SerializerMethodField()
    open_amount = serializers.DecimalField(max_digits=18, decimal_places=3, read_only=True)
    is_overdue = serializers.BooleanField(read_only=True)

    class Meta:
        model = SalesInvoice
        fields = HEADER_READ_FIELDS + ['invoice_no', 'source', 'source_display', 'status_display', 'sales_order',
                                       'order_no', 'due_date', 'settled_amount', 'open_amount', 'payment_status',
                                       'payment_status_display', 'is_overdue', 'vat_challan_no']

    def get_order_no(self, obj):
        return obj.sales_order.order_no if obj.sales_order_id else None


class SalesInvoiceDetailSerializer(HeaderDetailMixin, SalesInvoiceListSerializer):
    lines = SalesInvoiceLineSerializer(many=True, read_only=True)
    is_editable = serializers.BooleanField(read_only=True)
    deliveries = serializers.SerializerMethodField()
    settlements = serializers.SerializerMethodField()
    warehouse_name = serializers.SerializerMethodField()
    voucher_no = serializers.SerializerMethodField()
    voucher_status = serializers.SerializerMethodField()
    intercompany = serializers.SerializerMethodField()

    class Meta(SalesInvoiceListSerializer.Meta):
        fields = SalesInvoiceListSerializer.Meta.fields + HEADER_DETAIL_FIELDS + [
            'lines', 'is_editable', 'deliveries', 'settlements', 'milestone_percent', 'warehouse', 'warehouse_name',
            'journal_entry', 'voucher_no', 'voucher_status', 'reverse_reason', 'cancel_reason', 'intercompany']

    def get_intercompany(self, obj):
        from accounting.intercompany.utils.intercompany_service import summary_for
        return summary_for(obj)

    def get_deliveries(self, obj):
        return list(obj.deliveries.order_by('delivery_date').values('id', 'delivery_no', 'delivery_date',
                                                                     'vehicle_no', 'status'))

    def get_settlements(self, obj):
        from sales.receivables.utils.settlement_service import settlements_for
        return settlements_for(obj)

    def get_warehouse_name(self, obj):
        return label(obj.warehouse, 'name')

    def get_voucher_no(self, obj):
        return obj.journal_entry.doc_no if obj.journal_entry_id else None

    def get_voucher_status(self, obj):
        return obj.journal_entry.status if obj.journal_entry_id else None


class SalesInvoiceWriteSerializer(serializers.ModelSerializer):
    """Direct invoices: full document. Sourced invoices: header fields only (lines come from the source)."""
    lines = LineInputSerializer(many=True, required=False)
    warehouse = serializers.PrimaryKeyRelatedField(queryset=Warehouse.objects.all(), required=False, allow_null=True)
    # Forms send null for an empty optional field; blank means "use the invoice number".
    vat_challan_no = serializers.CharField(required=False, allow_blank=True, allow_null=True, max_length=60)

    class Meta:
        model = SalesInvoice
        fields = HEADER_WRITE_FIELDS + ['warehouse', 'vat_challan_no', 'lines']
        extra_kwargs = {'document_date': {'required': False}, 'customer': {'required': False}}
