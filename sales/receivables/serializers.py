from rest_framework import serializers

from accounting.receipt_management.models import Receipt
from accounting.tax_management.models import TaxCode
from customer_management.models import Customer
from sales.receivables.models import WithholdingCertificate


class CertificateSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source='customer.customer_name', read_only=True)
    certificate_type_display = serializers.CharField(source='get_certificate_type_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    tax_code_name = serializers.SerializerMethodField()
    receipt_no = serializers.SerializerMethodField()
    voucher_no = serializers.SerializerMethodField()
    settlements = serializers.SerializerMethodField()

    class Meta:
        model = WithholdingCertificate
        fields = ['id', 'company', 'document_no', 'customer', 'customer_name', 'certificate_type',
                  'certificate_type_display', 'tax_code', 'tax_code_name', 'certificate_no', 'certificate_date',
                  'receipt', 'receipt_no', 'amount', 'allocations', 'status', 'status_display', 'journal_entry',
                  'voucher_no', 'notes', 'reverse_reason', 'posted_at', 'created_at', 'settlements']

    def get_tax_code_name(self, obj):
        return obj.tax_code.code if obj.tax_code_id else None

    def get_receipt_no(self, obj):
        return obj.receipt.receipt_no if obj.receipt_id else None

    def get_voucher_no(self, obj):
        return obj.journal_entry.doc_no if obj.journal_entry_id else None

    def get_settlements(self, obj):
        return [{'target': s.target_reference, 'amount': s.amount, 'status': s.status}
                for s in obj.settlements.all()]


class AllocationSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=['invoice', 'ipc'], default='invoice')
    id = serializers.CharField()
    amount = serializers.DecimalField(max_digits=18, decimal_places=3, min_value=0)


class CertificateWriteSerializer(serializers.ModelSerializer):
    customer = serializers.PrimaryKeyRelatedField(queryset=Customer.objects.all(), required=False)
    tax_code = serializers.PrimaryKeyRelatedField(queryset=TaxCode.objects.all(), required=False, allow_null=True)
    receipt = serializers.PrimaryKeyRelatedField(queryset=Receipt.objects.all(), required=False, allow_null=True)
    allocations = AllocationSerializer(many=True, required=False)

    class Meta:
        model = WithholdingCertificate
        fields = ['customer', 'certificate_type', 'tax_code', 'certificate_no', 'certificate_date', 'receipt',
                  'amount', 'allocations', 'notes']

    def validate(self, attrs):
        company = self.context['company']
        for field in ('customer', 'receipt', 'tax_code'):
            value = attrs.get(field)
            if value is not None and value.company_id != company.pk:
                raise serializers.ValidationError({field: 'Must belong to the same company.'})
        if self.instance is None:
            for field in ('customer', 'certificate_type', 'certificate_no', 'certificate_date', 'amount'):
                if attrs.get(field) in (None, ''):
                    raise serializers.ValidationError({field: 'This field is required.'})
        return attrs
