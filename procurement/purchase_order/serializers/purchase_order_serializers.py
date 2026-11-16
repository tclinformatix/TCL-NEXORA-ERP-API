import logging
from decimal import Decimal

from rest_framework import serializers
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from procurement.purchase_order.models import (
    PurchaseOrder, PurchaseOrderAdjustment, PurchaseOrderAdjustmentDirection, PurchaseOrderStatusChoices,
    PurchaseOrderChallan,
)
from .purchase_order_line_item_serializers import POLineItemSerializer
from requisition_management.serializers.line_item_serializers import LineItemListSerializer

logger = logging.getLogger(__name__)


class POShopBillSerializer(serializers.ModelSerializer):
    """One shop's bill inside an employee-settled purchase."""

    shop_name = serializers.CharField(source='supplier.supplier_name', read_only=True)
    is_local_shop = serializers.BooleanField(source='supplier.is_local_shop', read_only=True)
    document_no = serializers.CharField(read_only=True)
    line_count = serializers.SerializerMethodField()

    class Meta:
        model = PurchaseOrderChallan
        fields = [
            'id', 'supplier', 'shop_name', 'is_local_shop',
            'challan_no', 'invoice_no', 'document_no', 'challan_date', 'remarks',
            'line_count', 'created_at',
        ]

    def get_line_count(self, obj):
        return obj.line_items.count()


class POListSerializer(serializers.ModelSerializer):
    """Lightweight PO list serializer."""

    status_display = serializers.CharField(source='get_status_display', read_only=True)
    # An employee purchase has no supplier — it names its shops instead, and
    # collapses to a count past two of them.
    supplier_name = serializers.SerializerMethodField()
    supplier_code = serializers.CharField(
        source='supplier.supplier_code', read_only=True, allow_null=True
    )
    purchase_currency_code = serializers.CharField(
        source='purchase_currency.code', read_only=True, allow_null=True
    )
    settlement_employee_name = serializers.CharField(
        source='settlement_employee.employee_full_name', read_only=True, allow_null=True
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
            # supplier (NULL on an employee-settled purchase)
            'supplier', 'supplier_name', 'supplier_code',
            # settlement
            'settlement_mode', 'settlement_employee', 'settlement_employee_name',
            # financials
            'subtotal', 'value_added_tax_amount', 'grand_total',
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

    def get_supplier_name(self, obj):
        if obj.supplier_id:
            return obj.supplier.supplier_name
        names = list(dict.fromkeys(
            obj.shop_bills.values_list('supplier__supplier_name', flat=True)
        ))
        if not names:
            return None
        if len(names) <= 2:
            return ' + '.join(names)
        return f'{len(names)} local shops'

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


class POAdjustmentSerializer(serializers.ModelSerializer):
    direction_display = serializers.CharField(source='get_direction_display', read_only=True)
    signed_amount = serializers.DecimalField(max_digits=18, decimal_places=3, read_only=True)

    class Meta:
        model = PurchaseOrderAdjustment
        fields = ['id', 'sequence', 'name', 'direction', 'direction_display', 'amount', 'signed_amount',
                  'in_item_cost']


class PODetailSerializer(POListSerializer):
    """Full PO detail serializer — extends list with line items and all header fields."""

    line_items = POLineItemSerializer(many=True, read_only=True)
    # DEPRECATED read-only aliases of the default_* header rates, kept so a client built
    # before the rename keeps working through a deploy. The header rates only pre-fill new
    # lines; new code must read default_value_added_tax_percentage /
    # default_advance_income_tax_percentage. Remove once no client reads these.
    value_added_tax_percentage = serializers.DecimalField(
        source='default_value_added_tax_percentage', max_digits=18, decimal_places=3, read_only=True,
    )
    advance_income_tax_percentage = serializers.DecimalField(
        source='default_advance_income_tax_percentage', max_digits=18, decimal_places=3, read_only=True,
    )

    # PO-level charges / deductions, applied once, after tax, to the grand total.
    adjustments = POAdjustmentSerializer(many=True, read_only=True)
    shop_bills = POShopBillSerializer(many=True, read_only=True)
    lines_total = serializers.SerializerMethodField()
    # Display breakdown, all derived from the stored totals (nothing new is stored):
    #   taxable = subtotal − line discounts; subtotal after VAT = taxable + VAT;
    #   net payable = grand_total (incl. VAT, net of AIT, ± adjustments).
    taxable_amount = serializers.SerializerMethodField()
    subtotal_after_vat = serializers.SerializerMethodField()
    net_payable = serializers.DecimalField(source='grand_total', max_digits=18, decimal_places=3, read_only=True)
    adjustments_added_total = serializers.SerializerMethodField()
    adjustments_deducted_total = serializers.SerializerMethodField()
    # How the PO's money reaches stock on receipt (po_costing): per line id the discount,
    # each adjustment's share, the item cost and the unit item cost (PO currency).
    cost_allocation = serializers.SerializerMethodField()
    # DEPRECATED read-only views of the adjustments in the shape of the fields they replaced,
    # so a client built before adjustments existed still shows a correct grand total through
    # a deploy. Remove once no client reads them.
    additional_discount_amount = serializers.SerializerMethodField()
    others_additional_particulars = serializers.SerializerMethodField()
    others_additional_particulars_amount = serializers.SerializerMethodField()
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
    intercompany = serializers.SerializerMethodField()

    class Meta(POListSerializer.Meta):
        fields = POListSerializer.Meta.fields + [
            'line_items', 'intercompany',
            # financials (full)
            'default_value_added_tax_percentage', 'value_added_tax_amount',
            'default_advance_income_tax_percentage', 'advance_income_tax_amount',
            'discount_amount',
            'adjustments', 'shop_bills',
            'lines_total', 'adjustments_added_total', 'adjustments_deducted_total',
            'taxable_amount', 'subtotal_after_vat', 'net_payable',
            'cost_allocation',
            # deprecated aliases
            'value_added_tax_percentage', 'advance_income_tax_percentage',
            'additional_discount_amount', 'others_additional_particulars', 'others_additional_particulars_amount',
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
            # advances: % of each bill recovered from the supplier's open advances
            'advance_recovery_percent',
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

    def get_intercompany(self, obj):
        from accounting.intercompany.utils.intercompany_service import summary_for
        return summary_for(obj)

    def to_representation(self, obj):
        # Loaded once per PO for the totals and deprecated aliases below. Deliberately not a
        # prefetch on the shared queryset: update_po replaces the rows and then serializes the
        # same instance, which a prefetch cache would answer with the old ones.
        self._adjustment_rows = list(obj.adjustments.all())
        return super().to_representation(obj)

    def _adjustment_sum(self, obj, direction):
        total = sum(
            (a.amount for a in self._adjustment_rows if a.direction == direction), Decimal('0')
        )
        return f'{total:.3f}'

    def get_lines_total(self, obj):
        # subtotal + VAT − AIT − line discounts: the figure adjustments are applied to.
        return f'{obj.subtotal + obj.value_added_tax_amount - obj.advance_income_tax_amount - obj.discount_amount:.3f}'

    def get_taxable_amount(self, obj):
        return f'{obj.subtotal - obj.discount_amount:.3f}'

    def get_subtotal_after_vat(self, obj):
        return f'{obj.subtotal - obj.discount_amount + obj.value_added_tax_amount:.3f}'

    def get_adjustments_added_total(self, obj):
        return self._adjustment_sum(obj, PurchaseOrderAdjustmentDirection.ADD)

    def get_adjustments_deducted_total(self, obj):
        return self._adjustment_sum(obj, PurchaseOrderAdjustmentDirection.DEDUCT)

    def get_cost_allocation(self, obj):
        from procurement.purchase_order.utils.po_costing import po_cost_plan

        try:
            plan = po_cost_plan(obj, adjustments=self._adjustment_rows)
        except Exception:
            # A display aid: a malformed legacy line must not take the whole PO detail down.
            logger.warning('PO %s: cost allocation could not be computed.', obj.pk, exc_info=True)
            return None

        def money(value):
            return f'{value:.3f}'

        return {
            str(line_id): {
                'discount': money(entry['discount']),
                'taxable': money(entry['taxable']),
                'item_cost_adjustment': money(entry['item_cost_adjustment']),
                'other_adjustment': money(entry['other_adjustment']),
                'item_cost': money(entry['item_cost']),
                'unit_item_cost': f"{entry['unit_item_cost']:.6f}",
                'adjustments': [
                    {'id': a['id'], 'name': a['name'], 'direction': a['direction'],
                     'in_item_cost': a['in_item_cost'], 'amount': money(a['amount'])}
                    for a in entry['adjustments']
                ],
            }
            for line_id, entry in plan.items()
        }

    def get_additional_discount_amount(self, obj):
        return self.get_adjustments_deducted_total(obj)

    def get_others_additional_particulars(self, obj):
        names = [a.name for a in self._adjustment_rows if a.direction == PurchaseOrderAdjustmentDirection.ADD]
        return '; '.join(names) or None

    def get_others_additional_particulars_amount(self, obj):
        return self.get_adjustments_added_total(obj)

    def get_can_raise_for_rfq(self,obj):
        if obj.status == PurchaseOrderStatusChoices.PENDING_APPROVAL:
            if PurchaseOrder.objects.filter(pk=obj.pk).first().source_rfq:
                return False
            return True
        return False

    def get_can_submit(self, obj):
        if obj.status != PurchaseOrderStatusChoices.DRAFT:
            return False
        if obj.is_employee_settled:
            # What stands in for "has a supplier" is "every item names its shop bill".
            return (
                obj.shop_bills.exists()
                and obj.line_items.exists()
                and not obj.line_items.filter(challan__isnull=True).exists()
            )
        return bool(obj.supplier_id)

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

        # Lines another live PO has already fully taken cannot be added here as well.
        from procurement.purchase_order.utils.raise_line_availability import open_lines
        return LineItemListSerializer(open_lines(excluded_qs), many=True).data

    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)
