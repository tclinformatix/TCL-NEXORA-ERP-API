from rest_framework import serializers

from accounting.electronic_banking.models import EFTInstruction, EFTInstructionItem


class EFTInstructionItemSerializer(serializers.ModelSerializer):
    payment_no = serializers.CharField(source='payment.payment_no', read_only=True)

    class Meta:
        model = EFTInstructionItem
        fields = ['id', 'payment', 'payment_no', 'amount']


class EFTInstructionListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = EFTInstruction
        fields = ['id', 'file_ref', 'company', 'bank_account', 'channel', 'file_format',
                  'status', 'status_display', 'total_amount', 'item_count', 'settlement_ref',
                  'created_at']


class EFTInstructionDetailSerializer(serializers.ModelSerializer):
    items = EFTInstructionItemSerializer(many=True, read_only=True)

    class Meta:
        model = EFTInstruction
        fields = ['id', 'file_ref', 'company', 'bank_account', 'channel', 'file_format', 'status',
                  'generated_content', 'settlement_ref', 'rejection_reason', 'total_amount',
                  'item_count', 'created_at', 'items']
