from rest_framework import serializers
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from procurement.purchase_order.models import PurchaseOrder, PurchaseOrderStatusChoices
from .purchase_order_line_item_serializers import POLineItemSerializer
from requisition_management.serializers.line_item_serializers import LineItemListSerializer


class POListSerializer(serializers.ModelSerializer):
    """Lightweight PO list serializer."""

    status_display = serializers.CharField(source='get_status_display', read_only=True)
    supplier_name = serializers.CharField(
        source='supplier.supplier_name', read_only=True, allow_null=True
    )
    supplier_code = serializers.CharField(
        source='supplier.supplier_code', read_only=True, allow_null=True
    )
    purchase_currency_code = serializers.CharField(
        source='purchase_currency.code', read_only=True, allow_null=True
    )
    requisition_no = serializers.SerializerMethodField()
    requisition_id = serializers.UUIDField(
        read_only=True, allow_null=True
    )
    source_rfq_no = serializers.CharField(
        source='source_rfq.rfq_no', read_only=True, allow_null=True
    )
    created_by_name = serializers.CharField(
        source='created_by.employee_full_name', read_only=True, allow_null=True
    )
    line_items_count = serializers.SerializerMethodField()

    class Meta:
        model = PurchaseOrder
        fields = [
            'id',
            'po_no',
            'status', 'status_display',
            # source
            'requisition', 'requisition_id',
            'requisition_no',
            'source_rfq', 'source_rfq_no',
            # supplier
            'supplier', 'supplier_name', 'supplier_code',
            # financials
            'subtotal', 'grand_total',
            'purchase_currency', 'purchase_currency_code',
            # delivery
            'expected_delivery_date',
            # counts
            'line_items_count',
            # audit
            'po_creation_mode',
            'created_by', 'created_by_name',
            'created_at',
            'last_updated_at',
        ]

    def get_line_items_count(self, obj):
        annotated = getattr(obj, 'line_items_total', None)  # set by fetch_pos
        return annotated if annotated is not None else obj.line_items.count()
    
    def get_requisition_no(self, obj):
        """
        Follow the link that exists, rather than the link po_creation_mode says
        should exist. Migrated orders carry 'MIGRATED_FROM_KGECOM' and were
        gated out by a mode check even though PurchaseOrder.requisition is set,
        so the requisition number they came from never reached the UI.
        """
        if obj.requisition_id and obj.requisition.requisition_no_id:
            return obj.requisition.requisition_no.requisition_no
        if hasattr(obj, 'first_tagged_requisition_no'):  # set by fetch_pos
            return obj.first_tagged_requisition_no
        first = obj.line_items.filter(tagged_requisition_line__isnull=False).first()
        if first:
            return first.tagged_requisition_line.requisition.requisition_no
        return None  # direct — no requisition behind this order


class PODetailSerializer(POListSerializer):
    """Full PO detail serializer — extends list with line items and all header fields."""

    line_items = POLineItemSerializer(many=True, read_only=True)
    last_updated_by_name = serializers.CharField(
        source='last_updated_by.employee_full_name', read_only=True, allow_null=True
    )
    approved_by_name = serializers.CharField(
        source='approved_by.employee_full_name', read_only=True, allow_null=True
    )
    purchaser_name = serializers.CharField(
        source='purchaser.employee_full_name', read_only=True, allow_null=True
    )
    purchase_currency_code = serializers.CharField(
        source='purchase_currency.code', read_only=True, allow_null=True
    )
    exchange_currency_code = serializers.CharField(
        source='exchange_currency.code', read_only=True, allow_null=True
    )
    terms_and_conditions_id = serializers.IntegerField(
        read_only=True, allow_null=True
    )
    terms_and_conditions_title = serializers.CharField(
        source='terms_and_conditions.title', read_only=True, allow_null=True
    )
    terms_and_conditions_template_text = serializers.SerializerMethodField()
    delivery_contact_person_name = serializers.CharField(
        source='delivery_contact_person.employee_full_name', read_only=True, allow_null=True
    )
    can_submit = serializers.SerializerMethodField()
    can_resubmit = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()
    can_raise_for_rfq = serializers.SerializerMethodField()
    excluded_lines = serializers.SerializerMethodField()
    requisition_detail = serializers.SerializerMethodField()
    
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta(POListSerializer.Meta):
        fields = POListSerializer.Meta.fields + [
            'line_items',
            # financials (full)
            'value_added_tax_percentage', 'value_added_tax_amount',
            'advance_income_tax_percentage', 'advance_income_tax_amount',
            'additional_discount_amount', 'discount_amount',
            'others_additional_particulars', 'others_additional_particulars_amount',
            # currency
            'exchange_currency', 'exchange_currency_code',
            'exchange_rate',
            'purchase_currency_code',
            # delivery
            'delivery_address',
            'delivery_contact_person', 'delivery_contact_person_name',
            'delivery_contact_person_contact_no',
            # terms
            'terms_and_conditions_id',
            'terms_and_conditions_title',
            'terms_and_conditions_text',
            'terms_and_conditions_template_text',
            'remarks',
            # purchaser
            'purchaser', 'purchaser_name',
            # approval
            'approved_at', 'approved_by', 'approved_by_name',
            # update
            'last_updated_by', 'last_updated_by_name',
            # actions
            'po_creation_mode',
            'can_submit', 'can_cancel','can_resubmit',
            'can_raise_for_rfq',
            'signatory_details','signatory_history',
            'excluded_lines',
            'requisition_detail',
        ]

    def get_can_raise_for_rfq(self,obj):
        if obj.status == PurchaseOrderStatusChoices.PENDING_APPROVAL:
            if PurchaseOrder.objects.filter(pk=obj.pk).first().source_rfq:
                return False
            return True
        return False

    def get_can_submit(self, obj):
        return obj.status == PurchaseOrderStatusChoices.DRAFT and bool(obj.supplier_id)

    def get_can_cancel(self, obj):
        return obj.status in (
            PurchaseOrderStatusChoices.DRAFT,
            PurchaseOrderStatusChoices.PENDING_APPROVAL,
        )
    
    def get_can_resubmit(self, obj):
        return obj.status in (
            PurchaseOrderStatusChoices.REJECTED,
        )

    def get_terms_and_conditions_template_text(self, obj):
        """Pristine template body, so the client can detect drift from the PO's own snapshot."""
        if not obj.terms_and_conditions_id:
            return None
        return obj.terms_and_conditions.terms_and_conditions


    def get_requisition_detail(self, obj):
        """Data-driven for the same reason as get_requisition_no above."""
        if obj.requisition_id and obj.requisition.requisition_no_id:
            req = obj.requisition.requisition_no
            return {
                'requisition_id': str(req.id),
                'requisition_no': req.requisition_no,
                'raised_for_po_id': str(obj.requisition.id),
                'raised_for_po_status_display': obj.requisition.get_status_display(),
            }
        first = obj.line_items.filter(tagged_requisition_line__isnull=False).first()
        if first:
            req = first.tagged_requisition_line.requisition
            return {
                'requisition_id': str(req.id),
                'requisition_no': req.requisition_no,
                'raised_for_po_id': None,
                'raised_for_po_status_display': None,
            }
        return None  # direct — no requisition behind this order

    def get_excluded_lines(self, obj):
        """
        The requisition lines this order did NOT take. Keyed off the links that
        exist rather than po_creation_mode — see get_requisition_no above.
        """
        included_ids = set(
            obj.line_items
            .filter(tagged_requisition_line__isnull=False)
            .values_list('tagged_requisition_line_id', flat=True)
        )

        if obj.requisition_id:
            # Raised for PO: the raise names the exact lines that were released.
            excluded_qs = obj.requisition.requisition_line_items.exclude(id__in=included_ids)

        else:
            # Straight from a requisition: reach it through a tagged line.
            if not included_ids:
                return []
            from requisition_management.models import RequisitionLineItem
            first = RequisitionLineItem.objects.filter(id__in=included_ids).select_related('requisition').first()
            if not first:
                return []
            excluded_qs = first.requisition.line_items.exclude(id__in=included_ids)

        return LineItemListSerializer(excluded_qs, many=True).data

    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)
