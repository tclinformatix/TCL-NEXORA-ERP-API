from rest_framework import serializers
from procurement.transaction_log.models import ProcurementTransactionLog


class TransactionLogSerializer(serializers.ModelSerializer):
    """Read-only serializer for ProcurementTransactionLog entries."""

    transaction_type_display = serializers.CharField(
        source='get_transaction_type_display', read_only=True
    )
    performed_by_name = serializers.SerializerMethodField()

    # Brief representations of linked chain objects
    raised_for_po_info = serializers.SerializerMethodField()
    rfq_info = serializers.SerializerMethodField()
    supplier_quotation_info = serializers.SerializerMethodField()
    comparison_info = serializers.SerializerMethodField()
    purchase_order_info = serializers.SerializerMethodField()

    class Meta:
        model = ProcurementTransactionLog
        fields = [
            'id',
            'transaction_type',
            'transaction_type_display',
            'description',
            'raised_for_po_info',
            'rfq_info',
            'supplier_quotation_info',
            'comparison_info',
            'purchase_order_info',
            'performed_by_name',
            'performed_at',
            'ip_address',
            'metadata',
        ]
        read_only_fields = fields

    def get_performed_by_name(self, obj):
        if obj.performed_by_id:
            return getattr(obj.performed_by, 'get_full_name', lambda: str(obj.performed_by))()
        return None

    def get_raised_for_po_info(self, obj):
        if obj.raised_for_po_id:
            return {
                'id': obj.raised_for_po_id,
                'status': obj.raised_for_po.status,
                'status_display': obj.raised_for_po.get_status_display(),
            }
        return None

    def get_rfq_info(self, obj):
        if obj.rfq_id:
            return {
                'id': str(obj.rfq_id),
                'rfq_no': obj.rfq.rfq_no,
                'status': obj.rfq.status,
                'status_display': obj.rfq.get_status_display(),
            }
        return None

    def get_supplier_quotation_info(self, obj):
        if obj.supplier_quotation_id:
            sq = obj.supplier_quotation
            return {
                'id': str(sq.id),
                'quotation_no': sq.quotation_no,
                'status': sq.quotation_status,
                'status_display': sq.get_quotation_status_display(),
                'supplier_name': sq.supplier.supplier_name if sq.supplier_id else None,
            }
        return None

    def get_comparison_info(self, obj):
        if obj.comparison_id:
            cs = obj.comparison
            return {
                'id': str(cs.id),
                'comparison_no': cs.comparison_no,
                'status': cs.comparison_status,
                'status_display': cs.get_comparison_status_display(),
            }
        return None

    def get_purchase_order_info(self, obj):
        if obj.purchase_order_id:
            po = obj.purchase_order
            return {
                'id': str(po.id),
                'po_no': po.po_no,
                'status': po.status,
                'status_display': po.get_status_display(),
                'supplier_name': po.supplier.supplier_name if po.supplier_id else None,
            }
        return None
