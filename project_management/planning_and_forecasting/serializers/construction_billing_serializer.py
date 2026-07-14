"""Serializers for Phase 11 client billing (IPC) and billing measurements."""

from rest_framework import serializers
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from ..models import (
    InterimPaymentCertificate, BillingMeasurement, RevenueRecognitionRun, SubcontractorRABill,
)


class BillingMeasurementSerializer(serializers.ModelSerializer):
    measurement_no = serializers.CharField(source='work_measurement.measurement_no', read_only=True, default=None)
    boq_code = serializers.CharField(source='work_measurement.boq_line.code', read_only=True, default=None)

    class Meta:
        model = BillingMeasurement
        fields = ['id', 'work_measurement', 'measurement_no', 'boq_code', 'ipc', 'billed_qty', 'billed_value']


class IPCListSerializer(serializers.ModelSerializer):
    contract_no = serializers.CharField(source='contract.contract_no', read_only=True, default=None)
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = InterimPaymentCertificate
        fields = [
            'id', 'company', 'contract', 'contract_no', 'ipc_no', 'period_from', 'period_to',
            'gross_work_value', 'net_certified_amount', 'status', 'status_display', 'created_at',
        ]


class IPCDetailSerializer(IPCListSerializer):
    billing_measurements = BillingMeasurementSerializer(many=True, read_only=True)
    journal_doc_no = serializers.CharField(source='journal_entry.doc_no', read_only=True, default=None)
    receipt_no = serializers.CharField(source='client_receipt.receipt_no', read_only=True, default=None)
    receipt_status = serializers.CharField(source='client_receipt.status', read_only=True, default=None)
    can_submit = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta(IPCListSerializer.Meta):
        fields = IPCListSerializer.Meta.fields + [
            'escalation_amount', 'retention_amount', 'advance_recovery_amount', 'tax_amount', 'vat_amount',
            'previous_cum_value', 'receipt_ref', 'client_receipt', 'receipt_no', 'receipt_status',
            'journal_entry', 'journal_doc_no',
            'certified_by', 'certified_at', 'updated_at', 'billing_measurements',
            'can_submit',
            'signatory_details','signatory_history'
        ]
    
    def get_can_submit(self,obj):
        if obj.status in ('draft','rejected'):
            return True
        return False

    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)


class RevenueRecognitionListSerializer(serializers.ModelSerializer):
    contract_no = serializers.CharField(source='contract.contract_no', read_only=True, default=None)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    method_display = serializers.CharField(source='get_method_display', read_only=True)

    class Meta:
        model = RevenueRecognitionRun
        fields = [
            'id', 'company', 'contract', 'contract_no', 'project', 'run_no', 'method', 'method_display',
            'as_of_date', 'period_label', 'percent_complete',
            'recognised_revenue_to_date', 'recognised_cost_to_date',
            'period_revenue', 'period_cost', 'billed_to_date', 'unbilled_amount', 'deferred_amount',
            'status', 'status_display', 'created_at',
        ]


class RevenueRecognitionDetailSerializer(RevenueRecognitionListSerializer):
    journal_doc_no = serializers.CharField(source='journal_entry.doc_no', read_only=True, default=None)
    wip_relief_no = serializers.CharField(source='wip_relief.relief_no', read_only=True, default=None)
    can_post = serializers.SerializerMethodField()
    can_reverse = serializers.SerializerMethodField()

    class Meta(RevenueRecognitionListSerializer.Meta):
        fields = RevenueRecognitionListSerializer.Meta.fields + [
            'contract_value_snapshot', 'estimated_cost_snapshot', 'cost_incurred_to_date',
            'journal_entry', 'journal_doc_no', 'wip_relief', 'wip_relief_no', 'posted_at', 'updated_at',
            'can_post','can_reverse'
        ]

    def get_can_post(self,obj):
        if obj.status == 'draft':
            return True
        return False
    
    def get_can_reverse(self,obj):
        if obj.status == 'posted':
            return True
        return False


class RABillListSerializer(serializers.ModelSerializer):
    package_no = serializers.CharField(source='package.package_no', read_only=True, default=None)
    status_display = serializers.CharField(source='get_status_display', read_only=True)

    class Meta:
        model = SubcontractorRABill
        fields = [
            'id', 'company', 'package', 'package_no', 'work_order', 'subcontractor', 'ra_no',
            'period_from', 'period_to', 'gross_work_value', 'net_payable_amount',
            'status', 'status_display', 'created_at',
        ]


class RABillDetailSerializer(RABillListSerializer):
    journal_doc_no = serializers.CharField(source='journal_entry.doc_no', read_only=True, default=None)
    payment_no = serializers.CharField(source='payment.payment_no', read_only=True, default=None)
    can_submit = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta(RABillListSerializer.Meta):
        fields = RABillListSerializer.Meta.fields + [
            'previous_cum_value', 'escalation_amount', 'material_recovery_amount', 'retention_amount',
            'advance_recovery_amount', 'ait_amount', 'vat_amount',
            'ap_payable_ref', 'payment', 'payment_no', 'payment_ref', 'journal_entry', 'journal_doc_no',
            'certified_by', 'certified_at', 'updated_at',
            'can_submit','signatory_details','signatory_history'
        ]

    def get_can_submit(self,obj):
        if obj.status in ('draft','rejected'):
            return True
        return False

    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)
