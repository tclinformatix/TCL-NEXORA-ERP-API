from rest_framework import serializers

from sales.common.serializers import label
from sales.delivery.models import Delivery, DeliveryAttachment, DeliveryLine


class DeliveryLineSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    uom_symbol = serializers.CharField(source='uom.symbol', read_only=True)
    batch_number = serializers.SerializerMethodField()
    bin_code = serializers.SerializerMethodField()
    ordered_quantity = serializers.DecimalField(source='sales_order_line.quantity', max_digits=18,
                                                decimal_places=3, read_only=True)
    unit_price = serializers.DecimalField(source='sales_order_line.unit_price', max_digits=18,
                                          decimal_places=3, read_only=True)
    uninvoiced_quantity = serializers.DecimalField(max_digits=18, decimal_places=3, read_only=True)
    memo_margin = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True, allow_null=True)

    class Meta:
        model = DeliveryLine
        fields = ['id', 'line_no', 'sales_order_line', 'item', 'item_name', 'item_sku', 'uom', 'uom_symbol',
                  'quantity', 'base_quantity', 'ordered_quantity', 'unit_price', 'bin', 'bin_code', 'batch',
                  'batch_number', 'serial_numbers', 'unit_cost', 'total_cost', 'memo_transfer_value',
                  'memo_margin', 'invoiced_quantity', 'uninvoiced_quantity']

    def get_batch_number(self, obj):
        return label(obj.batch, 'batch_number')

    def get_bin_code(self, obj):
        return label(obj.bin, 'code')


class DeliveryAttachmentSerializer(serializers.ModelSerializer):
    uploaded_by_name = serializers.SerializerMethodField()

    class Meta:
        model = DeliveryAttachment
        fields = ['id', 'original_name', 'file_kind', 'content_type', 'size', 'description', 'uploaded_by_name',
                  'uploaded_at']

    def get_uploaded_by_name(self, obj):
        return label(obj.uploaded_by, 'employee_full_name')


class DeliveryListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    customer_name = serializers.CharField(source='customer.customer_name', read_only=True)
    customer_code = serializers.CharField(source='customer.customer_code', read_only=True)
    order_no = serializers.CharField(source='sales_order.order_no', read_only=True)
    order_type = serializers.CharField(source='sales_order.order_type', read_only=True)
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    invoice_status = serializers.SerializerMethodField()
    memo_margin = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True, allow_null=True)

    class Meta:
        model = Delivery
        fields = ['id', 'company', 'company_name', 'delivery_no', 'delivery_date', 'sales_order', 'order_no',
                  'order_type', 'customer', 'customer_name', 'customer_code', 'warehouse', 'warehouse_name',
                  'vehicle_no', 'driver_name', 'ticket_no', 'status', 'status_display', 'cogs_amount',
                  'memo_transfer_value', 'memo_margin', 'invoice_status', 'dispatched_at', 'arrived_at', 'created_at']

    def get_invoice_status(self, obj):
        if obj.status not in ('DISPATCHED', 'DELIVERED') or obj.sales_order.order_type == 'INTERNAL_PROJECT':
            return None
        lines = list(obj.lines.all())
        invoiced = sum(l.invoiced_quantity for l in lines)
        if not invoiced:
            return 'NOT_INVOICED'
        return 'INVOICED' if all(l.invoiced_quantity >= l.quantity for l in lines) else 'PARTIALLY_INVOICED'


class DeliveryDetailSerializer(DeliveryListSerializer):
    lines = DeliveryLineSerializer(many=True, read_only=True)
    attachments = DeliveryAttachmentSerializer(many=True, read_only=True)
    ship_to_label = serializers.SerializerMethodField()
    project = serializers.CharField(source='sales_order.project_id', read_only=True)
    voucher_no = serializers.SerializerMethodField()
    voucher_status = serializers.SerializerMethodField()
    material_issue_no = serializers.SerializerMethodField()
    dispatched_by_name = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    intercompany = serializers.SerializerMethodField()

    class Meta(DeliveryListSerializer.Meta):
        fields = DeliveryListSerializer.Meta.fields + [
            'lines', 'attachments', 'ship_to', 'ship_to_label', 'project', 'driver_phone', 'received_by',
            'pod_notes', 'notes', 'journal_entry', 'voucher_no', 'voucher_status', 'material_issue',
            'material_issue_no', 'dispatched_by_name', 'created_by_name', 'reverse_reason', 'cancel_reason',
            'intercompany']

    def get_intercompany(self, obj):
        from accounting.intercompany.utils.intercompany_service import summary_for
        return summary_for(obj)

    def get_ship_to_label(self, obj):
        return str(obj.ship_to) if obj.ship_to_id else None

    def get_voucher_no(self, obj):
        return getattr(obj.journal_entry, 'doc_no', None) if obj.journal_entry_id else None

    def get_voucher_status(self, obj):
        return obj.journal_entry.status if obj.journal_entry_id else None

    def get_material_issue_no(self, obj):
        return obj.material_issue.issue_no if obj.material_issue_id else None

    def get_dispatched_by_name(self, obj):
        return label(obj.dispatched_by, 'employee_full_name')

    def get_created_by_name(self, obj):
        return label(obj.created_by, 'employee_full_name')


class DeliveryLineInputSerializer(serializers.Serializer):
    line = serializers.UUIDField()
    quantity = serializers.DecimalField(max_digits=18, decimal_places=3)
    bin = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    batch = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    serial_numbers = serializers.ListField(child=serializers.CharField(), required=False)


class DeliveryWriteSerializer(serializers.Serializer):
    sales_order = serializers.UUIDField(required=False)
    warehouse = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    delivery_date = serializers.DateField(required=False)
    vehicle_no = serializers.CharField(required=False, allow_blank=True, max_length=40)
    driver_name = serializers.CharField(required=False, allow_blank=True, max_length=120)
    driver_phone = serializers.CharField(required=False, allow_blank=True, max_length=40)
    ticket_no = serializers.CharField(required=False, allow_blank=True, max_length=60)
    ship_to = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    notes = serializers.CharField(required=False, allow_blank=True)
    lines = DeliveryLineInputSerializer(many=True, required=False)
