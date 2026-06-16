from decimal import Decimal

from django.db.models import Sum
from rest_framework import serializers

from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

from accounting.payment_management.models import (
    Payment, PaymentAllocation, PaymentBatch,
)


def build_payable_trace(payable, include_po_summary=False):
    """Source-document trace for a settlement target: Requisition → PO → GRN → Vendor Bill.

    Walks the procurement FK chain so the UI can show *what* a payment pays for.
    ``include_po_summary`` adds a PO-level settlement rollup (one extra aggregate
    query) — pass True for the detail view, False for list endpoints.
    """
    if not payable:
        return None
    grn = payable.grn
    po = payable.purchase_order
    req_raised = payable.requisition  # RequisitionRaisedForPO
    requisition_no = (
        req_raised.requisition_no.requisition_no
        if req_raised and req_raised.requisition_no_id else None
    )
    total = payable.total_amount or Decimal("0")
    settled = payable.settled_amount or Decimal("0")
    trace = {
        'payable_id': str(payable.pk),
        'supplier_name': getattr(payable.supplier, 'supplier_name', None),
        'grn_no': getattr(grn, 'grn_no', None),
        'po_no': getattr(po, 'po_no', None),
        'po_status': po.get_status_display() if po else None,
        'requisition_no': requisition_no,
        'total_amount': str(total),
        'settled_amount': str(settled),
        'remaining': str(total - settled),
        'status': payable.status,
        'vendor_bills': [
            {'id': str(b.id), 'bill_no': b.bill_no,
             'status': b.status, 'payment_status': b.payment_status}
            for b in payable.vendor_bills.all()
        ],
    }
    if include_po_summary and po:
        agg = po.payable_records.aggregate(total=Sum('total_amount'), settled=Sum('settled_amount'))
        po_total = agg['total'] or Decimal("0")
        po_settled = agg['settled'] or Decimal("0")
        trace['po_payment_rollup'] = {
            'total_amount': str(po_total),
            'settled_amount': str(po_settled),
            'remaining': str(po_total - po_settled),
            'fully_paid': bool(po_total > 0 and po_settled >= po_total),
        }
    return trace


class PaymentAllocationSerializer(serializers.ModelSerializer):
    payable_trace = serializers.SerializerMethodField()

    class Meta:
        model = PaymentAllocation
        fields = ['id', 'purchase_payable', 'target_content_type', 'target_object_id',
                  'allocated_amount', 'payable_trace']

    def get_payable_trace(self, obj):
        return build_payable_trace(obj.purchase_payable, include_po_summary=True)


class PaymentListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    payment_type_display = serializers.CharField(source='get_payment_type_display', read_only=True)
    bank_account_number = serializers.CharField(source='bank_account.account_number', read_only=True)

    class Meta:
        model = Payment
        fields = [
            'id', 'payment_no', 'payment_type', 'payment_type_display', 'payee_name',
            'supplier', 'bank_account', 'bank_account_number', 'amount', 'currency',
            'payment_method', 'payment_date', 'status', 'status_display', 'created_at',
        ]


class PaymentDetailSerializer(serializers.ModelSerializer):
    allocations = PaymentAllocationSerializer(many=True, read_only=True)
    allocated_total = serializers.SerializerMethodField()
    status_history = serializers.SerializerMethodField()
    # Dynamic signatory approval chain (consumed by the frontend SignatoryCard).
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()
    # Bank cash-leg + cheque coupling (completes the cash cycle visually).
    bank_transaction_info = serializers.SerializerMethodField()
    cheque_info = serializers.SerializerMethodField()

    class Meta:
        model = Payment
        fields = [
            'id', 'payment_no', 'company', 'payment_type', 'supplier',
            'payee_subsidiary_entity', 'payee_name', 'bank_account', 'ap_account',
            'payment_method', 'cheque', 'amount', 'currency', 'fx_rate',
            'withheld_ait', 'ait_account', 'payment_date', 'cost_center', 'narration',
            'status', 'bank_transaction', 'journal_entry', 'created_by', 'submitted_by',
            'approved_by', 'rejection_reason', 'created_at', 'posted_at',
            'allocations', 'allocated_total', 'status_history',
            'signatory_details', 'signatory_history',
            'bank_transaction_info', 'cheque_info',
        ]

    def get_allocated_total(self, obj):
        return str(obj.allocated_total)

    def get_bank_transaction_info(self, obj):
        txn = obj.bank_transaction
        if not txn:
            return None
        return {
            'id': str(txn.pk), 'txn_no': txn.txn_no, 'txn_type': txn.txn_type,
            'status': txn.status, 'amount': str(txn.amount),
        }

    def get_cheque_info(self, obj):
        cheque = obj.cheque
        if not cheque:
            return None
        return {
            'id': str(cheque.pk), 'cheque_number': cheque.cheque_number,
            'status': cheque.status, 'amount': str(cheque.amount),
        }

    def get_status_history(self, obj):
        return [
            {'from_status': h.from_status, 'to_status': h.to_status,
             'action_note': h.action_note, 'acted_at': h.acted_at}
            for h in obj.status_history.all()
        ]

    def get_signatory_details(self, obj):
        request = self.context.get('request')
        if not request:
            return {}
        return ERPSignatoryApprovalUtils.get_signatory_details(request, obj)

    def get_signatory_history(self, obj):
        request = self.context.get('request')
        if not request:
            return {}
        return ERPSignatoryApprovalUtils.get_signatory_history(request, obj)


class PaymentBatchSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentBatch
        fields = ['id', 'batch_no', 'company', 'bank_account', 'status', 'total_amount', 'created_at']
        read_only_fields = ['id', 'batch_no', 'total_amount', 'created_at']
