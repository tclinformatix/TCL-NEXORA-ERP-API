from rest_framework import serializers

from sales.common.serializers import (
    HEADER_DETAIL_FIELDS, HEADER_READ_FIELDS, HEADER_WRITE_FIELDS, LINE_READ_FIELDS, HeaderDetailMixin,
    HeaderReadMixin, LineInputSerializer, LineReadMixin, label,
)
from sales.sales_invoice.models import SalesInvoice, SalesInvoiceLine
from sales.sales_return.models import (
    CreditNote, CreditNoteLine, CreditNoteReason, DebitNote, DebitNoteLine, DebitNoteReason, ReturnCondition,
    SalesReturn, SalesReturnLine,
)


def _voucher(obj):
    entry = obj.journal_entry
    return (entry.doc_no, entry.status) if entry is not None else (None, None)


# ── sales return ────────────────────────────────────────────────────────────────────────────────

class SalesReturnLineSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    uom_symbol = serializers.CharField(source='uom.symbol', read_only=True)
    condition_display = serializers.CharField(source='get_condition_display', read_only=True)
    delivered_quantity = serializers.DecimalField(source='delivery_line.quantity', max_digits=18, decimal_places=3,
                                                  read_only=True)
    batch_number = serializers.SerializerMethodField()

    class Meta:
        model = SalesReturnLine
        fields = ['id', 'line_no', 'delivery_line', 'invoice_line', 'item', 'item_name', 'item_sku', 'uom',
                  'uom_symbol', 'quantity', 'base_quantity', 'delivered_quantity', 'condition', 'condition_display',
                  'batch', 'batch_number', 'serial_numbers', 'unit_cost', 'total_cost']

    def get_batch_number(self, obj):
        return label(obj.batch, 'batch_number')


class SalesReturnListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.company_name', read_only=True)
    customer_name = serializers.CharField(source='customer.customer_name', read_only=True)
    customer_code = serializers.CharField(source='customer.customer_code', read_only=True)
    delivery_no = serializers.CharField(source='delivery.delivery_no', read_only=True)
    invoice_no = serializers.SerializerMethodField()
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    credit_note_no = serializers.SerializerMethodField()

    class Meta:
        model = SalesReturn
        fields = ['id', 'company', 'company_name', 'return_no', 'return_date', 'customer', 'customer_name',
                  'customer_code', 'delivery', 'delivery_no', 'invoice', 'invoice_no', 'warehouse', 'warehouse_name',
                  'reason', 'status', 'status_display', 'total_cost', 'credit_note_no', 'created_at']

    def get_invoice_no(self, obj):
        return obj.invoice.invoice_no if obj.invoice_id else None

    def get_credit_note_no(self, obj):
        note = getattr(obj, 'credit_note', None)
        return note.note_no if note is not None else None


class SalesReturnDetailSerializer(SalesReturnListSerializer):
    lines = SalesReturnLineSerializer(many=True, read_only=True)
    credit_note = serializers.SerializerMethodField()
    voucher_no = serializers.SerializerMethodField()
    voucher_status = serializers.SerializerMethodField()
    received_by_name = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    intercompany = serializers.SerializerMethodField()

    class Meta(SalesReturnListSerializer.Meta):
        fields = SalesReturnListSerializer.Meta.fields + [
            'lines', 'notes', 'credit_note', 'journal_entry', 'voucher_no', 'voucher_status', 'received_by_name',
            'received_at', 'created_by_name', 'reverse_reason', 'cancel_reason', 'last_updated_at', 'intercompany']

    def get_intercompany(self, obj):
        from accounting.intercompany.utils.intercompany_service import summary_for
        return summary_for(obj)

    def get_credit_note(self, obj):
        note = getattr(obj, 'credit_note', None)
        if note is None:
            return None
        return {'id': str(note.pk), 'note_no': note.note_no, 'status': note.status,
                'status_display': note.get_status_display(), 'grand_total': note.grand_total}

    def get_voucher_no(self, obj):
        return _voucher(obj)[0]

    def get_voucher_status(self, obj):
        return _voucher(obj)[1]

    def get_received_by_name(self, obj):
        return label(obj.received_by, 'employee_full_name')

    def get_created_by_name(self, obj):
        return label(obj.created_by, 'employee_full_name')


class ReturnLineInputSerializer(serializers.Serializer):
    delivery_line = serializers.UUIDField()
    quantity = serializers.DecimalField(max_digits=18, decimal_places=3)
    condition = serializers.ChoiceField(choices=ReturnCondition.choices, required=False)
    serial_numbers = serializers.ListField(child=serializers.CharField(), required=False, allow_null=True)


class SalesReturnWriteSerializer(serializers.Serializer):
    delivery = serializers.UUIDField(required=False)
    invoice = serializers.PrimaryKeyRelatedField(queryset=SalesInvoice.objects.all(), required=False,
                                                 allow_null=True)
    warehouse = serializers.UUIDField(required=False, allow_null=True)
    return_date = serializers.DateField(required=False)
    reason = serializers.CharField(required=False, allow_blank=True, max_length=255)
    notes = serializers.CharField(required=False, allow_blank=True)
    lines = ReturnLineInputSerializer(many=True, required=False)


# ── notes ───────────────────────────────────────────────────────────────────────────────────────

class CreditNoteLineSerializer(LineReadMixin, serializers.ModelSerializer):
    class Meta:
        model = CreditNoteLine
        fields = LINE_READ_FIELDS + ['invoice_line', 'return_line']


class DebitNoteLineSerializer(LineReadMixin, serializers.ModelSerializer):
    class Meta:
        model = DebitNoteLine
        fields = LINE_READ_FIELDS


class _NoteListMixin(HeaderReadMixin, serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    reason_display = serializers.CharField(source='get_reason_display', read_only=True)
    invoice_no = serializers.SerializerMethodField()

    def get_invoice_no(self, obj):
        return obj.invoice.invoice_no if obj.invoice_id else None


class _NoteDetailMixin(HeaderDetailMixin, serializers.Serializer):
    is_editable = serializers.BooleanField(read_only=True)
    voucher_no = serializers.SerializerMethodField()
    voucher_status = serializers.SerializerMethodField()

    def get_voucher_no(self, obj):
        return _voucher(obj)[0]

    def get_voucher_status(self, obj):
        return _voucher(obj)[1]


class CreditNoteListSerializer(_NoteListMixin):
    unapplied_amount = serializers.DecimalField(max_digits=18, decimal_places=3, read_only=True)
    return_no = serializers.SerializerMethodField()

    class Meta:
        model = CreditNote
        fields = HEADER_READ_FIELDS + ['note_no', 'reason', 'reason_display', 'status_display', 'invoice',
                                       'invoice_no', 'sales_return', 'return_no', 'applied_amount',
                                       'unapplied_amount']

    def get_return_no(self, obj):
        return obj.sales_return.return_no if obj.sales_return_id else None


class CreditNoteDetailSerializer(_NoteDetailMixin, CreditNoteListSerializer):
    lines = CreditNoteLineSerializer(many=True, read_only=True)
    applications = serializers.SerializerMethodField()
    intercompany = serializers.SerializerMethodField()

    class Meta(CreditNoteListSerializer.Meta):
        fields = CreditNoteListSerializer.Meta.fields + HEADER_DETAIL_FIELDS + [
            'lines', 'is_editable', 'applications', 'journal_entry', 'voucher_no', 'voucher_status',
            'reverse_reason', 'cancel_reason', 'intercompany']

    def get_intercompany(self, obj):
        from accounting.intercompany.utils.intercompany_service import summary_for
        return summary_for(obj)

    def get_applications(self, obj):
        rows = obj.settlements.select_related('journal_entry').order_by('settlement_date', 'created_at')
        return [{'id': str(s.pk), 'date': s.settlement_date, 'target': s.target_reference, 'amount': s.amount,
                 'voucher_no': getattr(s.journal_entry, 'doc_no', None), 'status': s.status} for s in rows]


class DebitNoteListSerializer(_NoteListMixin):
    open_amount = serializers.DecimalField(max_digits=18, decimal_places=3, read_only=True)

    class Meta:
        model = DebitNote
        fields = HEADER_READ_FIELDS + ['note_no', 'reason', 'reason_display', 'status_display', 'invoice',
                                       'invoice_no', 'due_date', 'settled_amount', 'open_amount']


class DebitNoteDetailSerializer(_NoteDetailMixin, DebitNoteListSerializer):
    lines = DebitNoteLineSerializer(many=True, read_only=True)
    settlements = serializers.SerializerMethodField()

    class Meta(DebitNoteListSerializer.Meta):
        fields = DebitNoteListSerializer.Meta.fields + HEADER_DETAIL_FIELDS + [
            'lines', 'is_editable', 'settlements', 'journal_entry', 'voucher_no', 'voucher_status',
            'reverse_reason', 'cancel_reason']

    def get_settlements(self, obj):
        from sales.receivables.utils.settlement_service import settlements_for
        return settlements_for(obj)


class CreditLineInputSerializer(LineInputSerializer):
    invoice_line = serializers.PrimaryKeyRelatedField(queryset=SalesInvoiceLine.objects.all(), required=False,
                                                      allow_null=True)


class CreditNoteWriteSerializer(serializers.ModelSerializer):
    lines = CreditLineInputSerializer(many=True, required=False)
    invoice = serializers.PrimaryKeyRelatedField(queryset=SalesInvoice.objects.all(), required=False,
                                                 allow_null=True)
    reason = serializers.ChoiceField(choices=CreditNoteReason.choices, required=False)

    class Meta:
        model = CreditNote
        fields = HEADER_WRITE_FIELDS + ['invoice', 'reason', 'lines']
        extra_kwargs = {'document_date': {'required': False}, 'customer': {'required': False}}


class DebitNoteWriteSerializer(serializers.ModelSerializer):
    lines = LineInputSerializer(many=True, required=False)
    invoice = serializers.PrimaryKeyRelatedField(queryset=SalesInvoice.objects.all(), required=False,
                                                 allow_null=True)
    reason = serializers.ChoiceField(choices=DebitNoteReason.choices, required=False)

    class Meta:
        model = DebitNote
        fields = HEADER_WRITE_FIELDS + ['invoice', 'reason', 'lines']
        extra_kwargs = {'document_date': {'required': False}, 'customer': {'required': False}}
