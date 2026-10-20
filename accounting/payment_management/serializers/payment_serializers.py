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


def build_bill_trace(bill, reservation=None):
    """
    Settlement trace for a vendor bill: what it bills (PO, GRNs, requisition) and what is still
    open. ``reservation`` ({'amount', 'payments'} from APSettlementService.reservations) adds what
    other in-flight payments hold and what is still available to allocate.
    """
    if not bill:
        return None
    grns, requisitions = [], []
    for payable in bill.payable_records.all():
        if payable.grn_id and payable.grn.grn_no not in grns:
            grns.append(payable.grn.grn_no)
        raised = payable.requisition
        if raised and raised.requisition_no_id and raised.requisition_no.requisition_no not in requisitions:
            requisitions.append(raised.requisition_no.requisition_no)
    total = bill.total_payable or Decimal("0")
    reserved = (reservation or {}).get('amount') or Decimal("0")
    trace = {
        'vendor_bill_id': str(bill.pk),
        'bill_no': bill.bill_no,
        'supplier_invoice_no': bill.supplier_invoice_no,
        'supplier_invoice_date': bill.supplier_invoice_date.isoformat() if bill.supplier_invoice_date else None,
        'bill_type': bill.bill_type,
        'supplier_name': getattr(bill.supplier, 'supplier_name', None),
        'currency_code': getattr(bill.currency, 'code', None),
        'po_no': getattr(bill.purchase_order, 'po_no', None),
        'grn_nos': grns,
        'grn_no': ', '.join(grns) or None,
        'requisition_no': ', '.join(requisitions) or None,
        'total_amount': str(total),
        'ait_withheld_on_bill': str(bill.ait_amount or Decimal("0")),
        'settled_amount': str(bill.settled_amount or Decimal("0")),
        'credited_amount': str(bill.credited_amount or Decimal("0")),
        'advance_adjusted_amount': str(bill.advance_adjusted_amount or Decimal("0")),
        'payment_hold': bool(bill.payment_hold),
        'hold_reason': bill.hold_reason or '',
        'remaining': str(bill.open_amount),
        'reserved': str(reserved),
        'reserved_by': list((reservation or {}).get('payments') or []),
        'available': str(max(Decimal("0"), bill.open_amount - reserved)),
        'status': bill.payment_status,
    }
    return trace


class PaymentAllocationSerializer(serializers.ModelSerializer):
    payable_trace = serializers.SerializerMethodField()
    bill_trace = serializers.SerializerMethodField()

    class Meta:
        model = PaymentAllocation
        fields = ['id', 'vendor_bill', 'purchase_payable', 'target_content_type', 'target_object_id',
                  'allocated_amount', 'sequence', 'cost_center', 'bill_trace', 'payable_trace']

    def get_bill_trace(self, obj):
        return build_bill_trace(obj.vendor_bill)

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
            'supplier', 'payee_employee', 'bank_account', 'bank_account_number', 'amount', 'currency',
            'payment_method', 'payment_date', 'status', 'status_display', 'created_at',
            'advance_amount', 'allocation_strategy',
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
    # Advance part: where it may be used, and the vendor credit it became once posted.
    advance_purchase_order_no = serializers.CharField(source='advance_purchase_order.po_no', read_only=True, default=None)
    advance_project_name = serializers.CharField(source='advance_project.project_name', read_only=True, default=None)
    advance_po_headroom = serializers.SerializerMethodField()
    vendor_advances = serializers.SerializerMethodField()
    # Cash out of the bank (and the cheque's face value): amount − AIT withheld.
    net_amount = serializers.DecimalField(max_digits=18, decimal_places=3, read_only=True)
    # Employee payments: who is being paid, and (traceability only) which purchase.
    payee_employee_name = serializers.CharField(
        source='payee_employee.employee_full_name', read_only=True, default=None,
    )
    related_purchase_order_no = serializers.CharField(
        source='related_purchase_order.po_no', read_only=True, default=None,
    )

    class Meta:
        model = Payment
        fields = [
            'id', 'payment_no', 'company', 'payment_type', 'supplier',
            'payee_employee', 'payee_employee_name',
            'related_purchase_order', 'related_purchase_order_no',
            'payee_subsidiary_entity', 'payee_name', 'bank_account', 'ap_account',
            'payment_method', 'cheque', 'amount', 'currency', 'fx_rate',
            'withheld_ait', 'net_amount', 'ait_account', 'payment_date', 'cost_center', 'narration',
            'status', 'bank_transaction', 'journal_entry', 'created_by', 'submitted_by',
            'approved_by', 'rejection_reason', 'created_at', 'posted_at',
            'allocations', 'allocated_total', 'status_history',
            'signatory_details', 'signatory_history',
            'bank_transaction_info', 'cheque_info',
            'advance_amount', 'advance_purchase_order', 'advance_purchase_order_no',
            'advance_project', 'advance_project_name', 'advance_over_cap_reason', 'advance_po_headroom',
            'allocation_strategy', 'allocation_criteria', 'vendor_advances',
        ]

    def get_advance_po_headroom(self, obj):
        """PO value not yet billed or advanced (excluding this payment) — approvers compare it with the advance."""
        if not obj.advance_purchase_order_id:
            return None
        from procurement.vendor_advance.utils.vendor_advance_service import VendorAdvanceService
        return str(VendorAdvanceService.po_unbilled_value(obj.advance_purchase_order, exclude_payment_id=obj.pk))

    def get_vendor_advances(self, obj):
        return [
            {'id': str(a.pk), 'advance_no': a.advance_no, 'amount': str(a.amount),
             'adjusted_amount': str(a.adjusted_amount), 'refunded_amount': str(a.refunded_amount),
             'balance': str(a.balance), 'status': a.status}
            for a in obj.vendor_advances.all()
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
