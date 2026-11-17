from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from accounting.intercompany.models import (
    IntercompanyDeliveryLink, IntercompanyInvoiceLink, IntercompanyItemMap, IntercompanyOrderLink,
    IntercompanyRelation, IntercompanyReturnLink,
)
from accounting.intercompany.utils.intercompany_service import validate_relation

RELATION_FIELDS = (
    'company', 'buyer_company', 'seller_customer', 'due_from_account', 'ic_revenue_account', 'price_list',
    'buyer_vendor', 'due_to_account', 'receiving_warehouse', 'buyer_agent',
)


def _account(acc):
    return acc and {'id': str(acc.pk), 'code': acc.code, 'name': acc.name}


class IntercompanyRelationListSerializer(serializers.ModelSerializer):
    seller_name = serializers.CharField(source='company.company_name', read_only=True)
    buyer_name = serializers.CharField(source='buyer_company.company_name', read_only=True)
    seller_customer_name = serializers.CharField(source='seller_customer.customer_name', read_only=True)
    buyer_vendor_name = serializers.CharField(source='buyer_vendor.supplier_name', read_only=True)
    order_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = IntercompanyRelation
        fields = ('id', 'company', 'seller_name', 'buyer_company', 'buyer_name', 'seller_customer_name',
                  'buyer_vendor_name', 'is_active', 'order_count', 'last_updated_at')


class IntercompanyItemMapSerializer(serializers.ModelSerializer):
    seller_item_name = serializers.CharField(source='seller_item.name', read_only=True)
    seller_item_sku = serializers.CharField(source='seller_item.sku', read_only=True)
    buyer_item_name = serializers.CharField(source='buyer_item.name', read_only=True)
    buyer_item_sku = serializers.CharField(source='buyer_item.sku', read_only=True)
    buyer_uom_symbol = serializers.CharField(source='buyer_uom.symbol', read_only=True, default=None)

    class Meta:
        model = IntercompanyItemMap
        fields = ('id', 'seller_item', 'seller_item_name', 'seller_item_sku', 'buyer_item', 'buyer_item_name',
                  'buyer_item_sku', 'buyer_uom', 'buyer_uom_symbol')

    def validate(self, attrs):
        relation = self.context['relation']
        seller_item, buyer_item = attrs.get('seller_item'), attrs.get('buyer_item')
        uom = attrs.get('buyer_uom')
        errors = {}
        if seller_item.company_id != relation.company_id:
            errors['seller_item'] = f'{seller_item.name} is not a {relation.company.company_name} item.'
        if buyer_item.company_id != relation.buyer_company_id:
            errors['buyer_item'] = f'{buyer_item.name} is not a {relation.buyer_company.company_name} item.'
        if uom is not None and uom.company_id != relation.buyer_company_id:
            errors['buyer_uom'] = 'Choose a buyer unit.'
        if relation.item_maps.filter(seller_item=seller_item).exclude(pk=getattr(self.instance, 'pk', None)).exists():
            errors['seller_item'] = f'{seller_item.name} is already mapped.'
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class IntercompanyRelationDetailSerializer(serializers.ModelSerializer):
    seller_name = serializers.CharField(source='company.company_name', read_only=True)
    buyer_name = serializers.CharField(source='buyer_company.company_name', read_only=True)
    seller_customer_name = serializers.CharField(source='seller_customer.customer_name', read_only=True)
    buyer_vendor_name = serializers.CharField(source='buyer_vendor.supplier_name', read_only=True)
    receiving_warehouse_name = serializers.CharField(source='receiving_warehouse.name', read_only=True)
    buyer_agent_name = serializers.CharField(source='buyer_agent.employee_full_name', read_only=True)
    price_list_name = serializers.CharField(source='price_list.name', read_only=True, default=None)
    due_from = serializers.SerializerMethodField()
    due_to = serializers.SerializerMethodField()
    ic_revenue = serializers.SerializerMethodField()
    item_maps = IntercompanyItemMapSerializer(many=True, read_only=True)

    class Meta:
        model = IntercompanyRelation
        fields = ('id', 'company', 'seller_name', 'buyer_company', 'buyer_name', 'seller_customer',
                  'seller_customer_name', 'due_from_account', 'due_from', 'ic_revenue_account', 'ic_revenue',
                  'price_list', 'price_list_name', 'buyer_vendor', 'buyer_vendor_name', 'due_to_account', 'due_to',
                  'receiving_warehouse', 'receiving_warehouse_name', 'buyer_agent', 'buyer_agent_name',
                  'is_active', 'notes', 'item_maps', 'created_at', 'last_updated_at')

    def get_due_from(self, obj):
        return _account(obj.due_from_account)

    def get_due_to(self, obj):
        return _account(obj.due_to_account)

    def get_ic_revenue(self, obj):
        return _account(obj.ic_revenue_account)


class IntercompanyRelationWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = IntercompanyRelation
        fields = RELATION_FIELDS + ('is_active', 'notes')

    def validate(self, attrs):
        data = {f: attrs.get(f, getattr(self.instance, f, None) if self.instance else None) for f in RELATION_FIELDS}
        if self.instance is not None:
            for fixed in ('company', 'buyer_company'):
                if fixed in attrs and attrs[fixed] != getattr(self.instance, fixed):
                    raise serializers.ValidationError(
                        {fixed: 'The companies of a relation cannot change. Deactivate it and add a new one.'})
        try:
            validate_relation(data)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict)
        return attrs


class DeliveryLinkSerializer(serializers.ModelSerializer):
    delivery_no = serializers.CharField(source='delivery.delivery_no', read_only=True)
    delivery_status = serializers.CharField(source='delivery.status', read_only=True)
    grn_status = serializers.CharField(source='grn.status', read_only=True, default=None)

    class Meta:
        model = IntercompanyDeliveryLink
        fields = ('id', 'delivery', 'delivery_no', 'delivery_status', 'grn', 'grn_no', 'grn_status', 'status',
                  'message', 'created_at')


class InvoiceLinkSerializer(serializers.ModelSerializer):
    invoice_no = serializers.CharField(source='invoice.invoice_no', read_only=True)
    invoice_status = serializers.CharField(source='invoice.status', read_only=True)
    invoice_total = serializers.DecimalField(source='invoice.grand_total', max_digits=18, decimal_places=3,
                                             read_only=True)
    bill_status = serializers.CharField(source='vendor_bill.status', read_only=True, default=None)

    class Meta:
        model = IntercompanyInvoiceLink
        fields = ('id', 'invoice', 'invoice_no', 'invoice_status', 'invoice_total', 'vendor_bill', 'bill_no',
                  'bill_status', 'status', 'message', 'created_at')


class ReturnLinkSerializer(serializers.ModelSerializer):
    debit_note_no = serializers.CharField(source='debit_note.debit_note_no', read_only=True)
    debit_note_status = serializers.CharField(source='debit_note.status', read_only=True)
    reason_type = serializers.CharField(source='debit_note.reason_type', read_only=True)
    debit_note_total = serializers.DecimalField(source='debit_note.total_amount_base', max_digits=18,
                                                decimal_places=3, read_only=True)
    return_status = serializers.CharField(source='sales_return.status', read_only=True, default=None)
    note_status = serializers.CharField(source='credit_note.status', read_only=True, default=None)
    note_total = serializers.DecimalField(source='credit_note.grand_total', max_digits=18, decimal_places=3,
                                          read_only=True, default=None)

    class Meta:
        model = IntercompanyReturnLink
        fields = ('id', 'debit_note', 'debit_note_no', 'debit_note_status', 'reason_type', 'debit_note_total',
                  'sales_return', 'return_no', 'return_status', 'credit_note', 'note_no', 'note_status',
                  'note_total', 'status', 'message', 'created_at')


class OrderLinkSerializer(serializers.ModelSerializer):
    order_no = serializers.CharField(source='sales_order.order_no', read_only=True)
    order_status = serializers.CharField(source='sales_order.status', read_only=True)
    order_total = serializers.DecimalField(source='sales_order.grand_total', max_digits=18, decimal_places=3,
                                           read_only=True)
    po_no = serializers.CharField(source='purchase_order.po_no', read_only=True)
    po_status = serializers.CharField(source='purchase_order.status', read_only=True)
    po_total = serializers.DecimalField(source='purchase_order.grand_total', max_digits=18, decimal_places=3,
                                        read_only=True)
    deliveries = DeliveryLinkSerializer(many=True, read_only=True)
    invoices = InvoiceLinkSerializer(many=True, read_only=True)
    returns = ReturnLinkSerializer(many=True, read_only=True)

    class Meta:
        model = IntercompanyOrderLink
        fields = ('id', 'sales_order', 'order_no', 'order_status', 'order_total', 'purchase_order', 'po_no',
                  'po_status', 'po_total', 'deliveries', 'invoices', 'returns', 'created_at')
