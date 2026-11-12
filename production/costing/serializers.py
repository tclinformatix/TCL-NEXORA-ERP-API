from rest_framework import serializers

from production.costing.models import OverheadTrueUpLine, OverheadTrueUpRun
from production.production_order.serializers import SignatoryMixin


class TrueUpLineSerializer(serializers.ModelSerializer):
    cost_center_name = serializers.CharField(source='cost_center.cost_center_name', read_only=True)
    kind_display = serializers.CharField(source='get_kind_display', read_only=True)

    class Meta:
        model = OverheadTrueUpLine
        fields = ['id', 'cost_center', 'cost_center_name', 'kind', 'kind_display', 'actual_amount',
                  'absorbed_amount', 'variance', 'pending_amount', 'spend_detail']


class TrueUpListSerializer(serializers.ModelSerializer):
    period_name = serializers.CharField(source='fiscal_period.name', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = OverheadTrueUpRun
        fields = ['id', 'company', 'run_no', 'fiscal_period', 'period_name', 'date_from', 'date_to', 'status',
                  'status_display', 'total_actual', 'total_absorbed', 'total_variance', 'pending_amount',
                  'computed_at', 'posted_at', 'created_at']


class TrueUpDetailSerializer(SignatoryMixin, TrueUpListSerializer):
    lines = TrueUpLineSerializer(many=True, read_only=True)
    voucher = serializers.SerializerMethodField()
    drift = serializers.SerializerMethodField()
    not_configured = serializers.SerializerMethodField()
    is_editable = serializers.BooleanField(read_only=True)
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta(TrueUpListSerializer.Meta):
        fields = TrueUpListSerializer.Meta.fields + [
            'remarks', 'rejection_reason', 'cancel_reason', 'approved_at', 'lines', 'voucher', 'drift',
            'not_configured', 'is_editable', 'signatory_details', 'signatory_history']

    def get_voucher(self, obj):
        entry = obj.journal_entry
        return {'id': entry.pk, 'doc_no': entry.doc_no, 'status': entry.status} if entry else None

    def get_drift(self, obj):
        from production.costing.utils.overhead_true_up_service import drift
        return drift(obj)

    def get_not_configured(self, obj):
        from django.core.exceptions import ValidationError
        from production.costing.models import TRUE_UP_EDITABLE
        from production.costing.utils.overhead_true_up_service import compute
        if obj.status not in TRUE_UP_EDITABLE:
            return []
        try:
            return compute(obj.company, obj.date_from, obj.date_to)['not_configured']
        except ValidationError:
            return []
