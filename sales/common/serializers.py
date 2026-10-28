"""Serializer pieces shared by the sales document APIs."""
from rest_framework import serializers

from accounting.tax_management.models import TaxCode
from inventory_management.models import Item, UnitOfMeasure


def label(obj, *attrs):
    if obj is None:
        return None
    return next((getattr(obj, a) for a in attrs if getattr(obj, a, None)), str(obj))


class LineInputSerializer(serializers.Serializer):
    """One line as entered; a blank ``unit_price`` is priced from the price lists."""
    id = serializers.UUIDField(required=False)
    item = serializers.PrimaryKeyRelatedField(queryset=Item.objects.all())
    uom = serializers.PrimaryKeyRelatedField(queryset=UnitOfMeasure.objects.all(), required=False, allow_null=True)
    quantity = serializers.DecimalField(max_digits=18, decimal_places=3)
    unit_price = serializers.DecimalField(max_digits=18, decimal_places=3, required=False, allow_null=True)
    discount_percent = serializers.DecimalField(max_digits=6, decimal_places=3, required=False, allow_null=True)
    discount_amount = serializers.DecimalField(max_digits=18, decimal_places=3, required=False, allow_null=True)
    tax_code = serializers.PrimaryKeyRelatedField(queryset=TaxCode.objects.all(), required=False, allow_null=True)
    description = serializers.CharField(required=False, allow_blank=True, max_length=255)


LINE_READ_FIELDS = [
    'id', 'line_no', 'item', 'item_name', 'item_sku', 'description', 'uom', 'uom_symbol', 'quantity', 'unit_price',
    'price_source', 'price_list', 'discount_percent', 'discount_amount', 'tax_code', 'tax_code_name', 'tax_rate',
    'gross_amount', 'line_discount', 'header_discount', 'net_amount', 'tax_amount', 'line_total',
]


class LineReadMixin(serializers.Serializer):
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    uom_symbol = serializers.CharField(source='uom.symbol', read_only=True)
    tax_code_name = serializers.SerializerMethodField()

    def get_tax_code_name(self, obj):
        return label(obj.tax_code, 'code')


HEADER_READ_FIELDS = [
    'id', 'company', 'company_name', 'customer', 'customer_name', 'customer_code', 'document_date', 'currency',
    'currency_code', 'exchange_rate', 'price_list', 'price_list_name', 'payment_term', 'payment_term_name',
    'salesperson', 'salesperson_name', 'ship_to', 'ship_to_label', 'project', 'project_name', 'customer_reference',
    'header_discount_percent', 'header_discount_amount', 'gross_amount', 'discount_amount', 'net_amount',
    'tax_amount', 'grand_total', 'status', 'created_at', 'last_updated_at',
]

HEADER_DETAIL_FIELDS = [
    'notes', 'terms', 'approved_by', 'approved_by_name', 'approved_at', 'rejection_reason', 'created_by_name',
    'signatory_details', 'signatory_history',
]

HEADER_WRITE_FIELDS = [
    'customer', 'document_date', 'currency', 'exchange_rate', 'price_list', 'payment_term', 'salesperson',
    'ship_to', 'project', 'customer_reference', 'header_discount_percent', 'header_discount_amount', 'notes',
    'terms',
]


class HeaderReadMixin(serializers.Serializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    customer_name = serializers.CharField(source='customer.customer_name', read_only=True)
    customer_code = serializers.CharField(source='customer.customer_code', read_only=True)
    currency_code = serializers.SerializerMethodField()
    price_list_name = serializers.SerializerMethodField()
    payment_term_name = serializers.SerializerMethodField()
    salesperson_name = serializers.SerializerMethodField()
    ship_to_label = serializers.SerializerMethodField()
    project_name = serializers.SerializerMethodField()

    def get_currency_code(self, obj):
        return label(obj.currency, 'code')

    def get_price_list_name(self, obj):
        return f'{obj.price_list.code} — {obj.price_list.name}' if obj.price_list else None

    def get_payment_term_name(self, obj):
        return label(obj.payment_term, 'name')

    def get_salesperson_name(self, obj):
        return label(obj.salesperson, 'employee_full_name')

    def get_ship_to_label(self, obj):
        return str(obj.ship_to) if obj.ship_to else None

    def get_project_name(self, obj):
        return label(obj.project, 'project_name')


class HeaderDetailMixin(serializers.Serializer):
    approved_by_name = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    def get_approved_by_name(self, obj):
        return label(obj.approved_by, 'employee_full_name')

    def get_created_by_name(self, obj):
        return label(obj.created_by, 'employee_full_name')

    def _signatory(self, obj, method):
        from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
        request = self.context.get('request')
        return getattr(ERPSignatoryApprovalUtils, method)(request, obj) if request else {}

    def get_signatory_details(self, obj):
        return self._signatory(obj, 'get_signatory_details')

    def get_signatory_history(self, obj):
        return self._signatory(obj, 'get_signatory_history')
