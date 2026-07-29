from rest_framework import serializers

from inventory_management.gl_reconciliation.models import (
    InventoryControlAccount, InventoryGLReconciliation,
    InventoryReconciliationAction, InventoryReconciliationLine,
)


class InventoryControlAccountSerializer(serializers.ModelSerializer):
    account_code = serializers.CharField(source='account.code', read_only=True)
    account_name = serializers.CharField(source='account.name', read_only=True)
    company_name = serializers.CharField(source='company.company_name', read_only=True)

    class Meta:
        model = InventoryControlAccount
        fields = [
            'id', 'company', 'company_name', 'account', 'account_code', 'account_name',
            'is_active', 'auto_registered', 'notes', 'created_at', 'last_updated_at',
        ]
        read_only_fields = ['id', 'auto_registered', 'created_at', 'last_updated_at']


class InventoryReconciliationLineSerializer(serializers.ModelSerializer):
    bucket_display = serializers.CharField(source='get_bucket_display', read_only=True)
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True)
    item_name = serializers.CharField(source='item.name', read_only=True)
    account_code = serializers.CharField(source='account.code', read_only=True)

    class Meta:
        model = InventoryReconciliationLine
        fields = [
            'id', 'bucket', 'bucket_display', 'description', 'amount',
            'account', 'account_code', 'warehouse', 'warehouse_name',
            'item', 'item_name', 'reference', 'document_date',
            'is_explained', 'detail',
        ]


class InventoryReconciliationActionSerializer(serializers.ModelSerializer):
    document_type_display = serializers.CharField(source='get_document_type_display', read_only=True)

    class Meta:
        model = InventoryReconciliationAction
        fields = [
            'id', 'line', 'document_type', 'document_type_display',
            'document_id', 'document_reference', 'amount', 'notes', 'created_at',
        ]


class InventoryGLReconciliationListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    period_name = serializers.CharField(source='period.name', read_only=True)
    is_reconciled = serializers.BooleanField(read_only=True)

    class Meta:
        model = InventoryGLReconciliation
        fields = [
            'id', 'reconciliation_no', 'company', 'company_name',
            'period', 'period_name', 'as_of_date', 'status', 'status_display',
            'ledger_value', 'balance_value', 'gl_value', 'gross_variance',
            'explained_total', 'residual_variance', 'subledger_drift',
            'is_reconciled', 'last_run_at', 'created_at',
        ]


class InventoryGLReconciliationDetailSerializer(InventoryGLReconciliationListSerializer):
    lines = InventoryReconciliationLineSerializer(many=True, read_only=True)
    actions = InventoryReconciliationActionSerializer(many=True, read_only=True)
    approved_by_name = serializers.CharField(source='approved_by.name', read_only=True)
    closed_by_name = serializers.CharField(source='closed_by.name', read_only=True)
    created_by_name = serializers.CharField(source='created_by.name', read_only=True)

    class Meta(InventoryGLReconciliationListSerializer.Meta):
        fields = InventoryGLReconciliationListSerializer.Meta.fields + [
            'lines', 'actions', 'remarks', 'override_reason',
            'approved_by_name', 'approved_at', 'closed_by_name', 'closed_at',
            'rejection_reason', 'rejected_at', 'reopen_reason', 'reopened_at',
            'created_by_name', 'is_editable',
        ]


class ReconciliationCreateSerializer(serializers.Serializer):
    company_id = serializers.CharField()
    period_id = serializers.CharField()
    as_of_date = serializers.DateField(required=False, allow_null=True)
    remarks = serializers.CharField(required=False, allow_blank=True, allow_null=True)


class RouteLineSerializer(serializers.Serializer):
    line_id = serializers.CharField()
    document_type = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    warehouse_id = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    cost_center_id = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True, allow_null=True)
