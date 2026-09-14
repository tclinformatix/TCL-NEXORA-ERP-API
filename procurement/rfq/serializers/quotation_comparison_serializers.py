from rest_framework import serializers
from procurement.quotation.models import SupplierQuotationComparison, ComparisonLineAward,SupplierQuotationStatus,QuotationComparisonStatus,PurchaseOrder
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

class ComparisonLineAwardSerializer(serializers.ModelSerializer):
    """Per-line award — shows which supplier won this RFQ line."""

    rfq_line_item_line_no = serializers.IntegerField(
        source='rfq_line_item.line_no', read_only=True
    )
    rfq_line_item_item_name = serializers.SerializerMethodField()
    rfq_line_item_quantity = serializers.DecimalField(
        source='rfq_line_item.quantity', max_digits=18, decimal_places=3, read_only=True
    )

    # Awarded quotation line fields
    awarded_supplier_id = serializers.SerializerMethodField()
    awarded_supplier_name = serializers.SerializerMethodField()
    awarded_unit_price = serializers.SerializerMethodField()
    awarded_line_total = serializers.SerializerMethodField()
    awarded_quotation_no = serializers.SerializerMethodField()

    created_by_name = serializers.CharField(
        source='created_by.employee_full_name', read_only=True, allow_null=True
    )
    last_updated_by_name = serializers.CharField(
        source='last_updated_by.employee_full_name', read_only=True, allow_null=True
    )

    class Meta:
        model = ComparisonLineAward
        fields = [
            'id',
            'comparison',
            'rfq_line_item',
            'rfq_line_item_line_no',
            'rfq_line_item_item_name',
            'rfq_line_item_quantity',
            # awarded info
            'awarded_quotation_line',
            'awarded_supplier_id',
            'awarded_supplier_name',
            'awarded_unit_price',
            'awarded_line_total',
            'awarded_quotation_no',
            'award_notes',
            # audit
            'created_by', 'created_by_name',
            'created_at',
            'last_updated_by', 'last_updated_by_name',
            'last_updated_at',
        ]
        read_only_fields = ['id', 'comparison']

    def get_rfq_line_item_item_name(self, obj):
        item = obj.rfq_line_item.item if obj.rfq_line_item_id else None
        return getattr(item, 'name', None) if item else None

    def get_awarded_supplier_id(self, obj):
        supplier = obj.awarded_supplier
        return str(supplier.id) if supplier else None

    def get_awarded_supplier_name(self, obj):
        supplier = obj.awarded_supplier
        return supplier.supplier_name if supplier else None

    def get_awarded_unit_price(self, obj):
        if obj.awarded_quotation_line_id:
            return str(obj.awarded_quotation_line.unit_price)
        return None

    def get_awarded_line_total(self, obj):
        if obj.awarded_quotation_line_id:
            return str(obj.awarded_quotation_line.line_total)
        return None

    def get_awarded_quotation_no(self, obj):
        if obj.awarded_quotation_line_id:
            return obj.awarded_quotation_line.supplier_quotation.quotation_no
        return None


class ComparisonListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for CS list views."""

    status_display = serializers.CharField(
        source='get_comparison_status_display', read_only=True
    )
    rfq_no = serializers.CharField(source='rfq.rfq_no', read_only=True)
    created_by_name = serializers.CharField(
        source='created_by.employee_full_name', read_only=True, allow_null=True
    )
    awards_count = serializers.SerializerMethodField()
    unawarded_count = serializers.SerializerMethodField()
    compared_quotations_count = serializers.SerializerMethodField()

    class Meta:
        model = SupplierQuotationComparison
        fields = [
            'id',
            'comparison_no',
            'rfq', 'rfq_no',
            'comparison_status', 'status_display',
            'awards_count',
            'unawarded_count',
            'compared_quotations_count',
            'recommendation_notes',
            'created_by', 'created_by_name',
            'created_at',
            'last_updated_at',
        ]

    # `fetch_comparisons` prefetches line_awards; filtering the manager bypassed that
    # and ran two count queries per row. Counting the loaded rows costs nothing.
    def get_awards_count(self, obj):
        return sum(1 for award in obj.line_awards.all() if award.awarded_quotation_line_id is not None)

    def get_unawarded_count(self, obj):
        return sum(1 for award in obj.line_awards.all() if award.awarded_quotation_line_id is None)

    def get_compared_quotations_count(self, obj):
        return obj.compared_quotations.count()


class ComparisonDetailSerializer(ComparisonListSerializer):
    """
    Full CS detail — extends list with:
    - nested line_awards
    - comparison_grid (per-line × per-supplier price matrix)
    - supplier_summary (per-supplier total awarded value)
    """

    line_awards = ComparisonLineAwardSerializer(many=True, read_only=True)
    comparison_grid = serializers.SerializerMethodField()
    supplier_summary = serializers.SerializerMethodField()

    approved_by_name = serializers.CharField(
        source='approved_by.employee_full_name', read_only=True, allow_null=True
    )
    rejected_by_name = serializers.CharField(
        source='rejected_by.employee_full_name', read_only=True, allow_null=True
    )
    last_updated_by_name = serializers.CharField(
        source='last_updated_by.employee_full_name', read_only=True, allow_null=True
    )
    can_submit = serializers.SerializerMethodField()
    can_re_draft = serializers.SerializerMethodField()
    can_re_submit = serializers.SerializerMethodField()
    compared_quotations_info = serializers.SerializerMethodField()
    requisition = serializers.CharField(source='rfq.raised_requisition_for_po.requisition_no.pk',read_only=True)
    requisition_no = serializers.CharField(source='rfq.raised_requisition_for_po.requisition_no.requisition_no',read_only=True)
    po = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta(ComparisonListSerializer.Meta):
        fields = ComparisonListSerializer.Meta.fields + [
            'line_awards',
            'comparison_grid',
            'supplier_summary',
            'compared_quotations_info',
            'rejection_reason',
            'requisition',
            'requisition_no','po',
            'approved_at', 'approved_by', 'approved_by_name',
            'rejected_at', 'rejected_by', 'rejected_by_name',
            'can_submit','can_re_draft','can_re_submit',
            'last_updated_by', 'last_updated_by_name',
            'signatory_details','signatory_history',
        ]

    def get_po(self,obj):
        pos = [{'po':x.id,'po_no':x.po_no} for x in PurchaseOrder.objects.filter(source_rfq=obj.rfq)]
        return pos

    def get_can_submit(self,obj):
        if obj.comparison_status == QuotationComparisonStatus.DRAFT:
            return True
        return False
    
    def get_can_re_draft(self,obj):
        if obj.comparison_status == QuotationComparisonStatus.REJECTED:
            return True
        return False
    
    def get_can_re_submit(self,obj):
        if obj.comparison_status == QuotationComparisonStatus.DRAFT:
            return True
        return False

    def get_compared_quotations_info(self, obj):
        return [
            {
                'id': str(sq.id),
                'quotation_no': sq.quotation_no,
                'supplier_id': str(sq.supplier_id),
                'supplier_name': sq.supplier.supplier_name,
                'grand_total': str(sq.grand_total),
                'status': sq.quotation_status,
            }
            for sq in obj.compared_quotations.select_related('supplier').all()
        ]

    def get_comparison_grid(self, obj):
        """
        Build the per-line × per-supplier price matrix.

        Structure:
        [
          {
            "rfq_line_item_id": "...",
            "line_no": 1,
            "item_name": "...",
            "quantity": "10.000",
            "supplier_prices": {
              "supplier-uuid": {
                "quotation_line_id": "...",
                "quotation_no": "...",
                "unit_price": "100.000",
                "line_total": "1150.000",
                "vat_pct": "15.000",
                "ait_pct": "5.000",
                "discount": "0.000"
              }
            },
            "current_award": {
              "award_id": "...",
              "awarded_to_supplier_id": "...",
              "awarded_to_supplier_name": "...",
              "awarded_quotation_line_id": "..."
            } | null
          }
        ]
        """
        from procurement.quotation.models import SupplierQuotationLineItems

        # Index: rfq_line_item_id → award
        awards_map = {
            str(a.rfq_line_item_id): a
            for a in obj.line_awards.select_related(
                'rfq_line_item',
                'awarded_quotation_line__supplier_quotation__supplier',
            ).all()
        }

        # Index: (rfq_line_item_id, supplier_id) → sq_line
        sq_lines = (
            SupplierQuotationLineItems.objects
            .filter(supplier_quotation__in=obj.compared_quotations.all())
            .select_related(
                'supplier_quotation__supplier',
                'rfq_line_item',
            )
        )
        price_map = {}  # rfq_line_item_id → {supplier_id: sq_line}
        for sq_line in sq_lines:
            if not sq_line.rfq_line_item_id:
                continue
            li_key = str(sq_line.rfq_line_item_id)
            sup_key = str(sq_line.supplier_quotation.supplier_id)
            price_map.setdefault(li_key, {})[sup_key] = sq_line

        # Build grid ordered by RFQ line_no
        rfq_line_items = obj.rfq.rfq_line_items.select_related(
            'tagged_requisition_line__requisition_item',
            'tagged_po_line__item',
        ).order_by('line_no')

        grid = []
        for rli in rfq_line_items:
            li_key = str(rli.id)
            item = rli.item
            item_name = getattr(item, 'name', None) if item else None

            supplier_prices = {}
            for sup_id, sq_line in (price_map.get(li_key) or {}).items():
                supplier_prices[sup_id] = {
                    'quotation_line_id': str(sq_line.id),
                    'quotation_no': sq_line.supplier_quotation.quotation_no,
                    'unit_price': str(sq_line.unit_price),
                    'line_total': str(sq_line.line_total),
                    'vat_pct': str(sq_line.value_added_tax_percentage),
                    'ait_pct': str(sq_line.advance_income_tax_percentage),
                    'discount': str(sq_line.discount_amount),
                }

            award = awards_map.get(li_key)
            current_award = None
            if award and award.awarded_quotation_line_id:
                supplier = award.awarded_supplier
                current_award = {
                    'award_id': str(award.id),
                    'awarded_to_supplier_id': str(supplier.id) if supplier else None,
                    'awarded_to_supplier_name': supplier.supplier_name if supplier else None,
                    'awarded_quotation_line_id': str(award.awarded_quotation_line_id),
                }

            grid.append({
                'rfq_line_item_id': li_key,
                'line_no': rli.line_no,
                'item_id': str(item.id) if item else None,
                'item_name': item_name,
                'quantity': str(rli.quantity),
                'supplier_prices': supplier_prices,
                'current_award': current_award,
            })

        return grid

    def get_supplier_summary(self, obj):
        """
        Per-supplier totals for awarded lines only.
        [{"supplier_id": ..., "supplier_name": ..., "total_awarded_lines": N, "awarded_grand_total": ...}]
        """
        from decimal import Decimal
        summary = {}
        for award in obj.line_awards.filter(
            awarded_quotation_line__isnull=False
        ).select_related(
            'awarded_quotation_line__supplier_quotation__supplier'
        ):
            supplier = award.awarded_supplier
            if not supplier:
                continue
            sup_key = str(supplier.id)
            if sup_key not in summary:
                summary[sup_key] = {
                    'supplier_id': sup_key,
                    'supplier_name': supplier.supplier_name,
                    'total_awarded_lines': 0,
                    'awarded_grand_total': Decimal('0'),
                }
            summary[sup_key]['total_awarded_lines'] += 1
            summary[sup_key]['awarded_grand_total'] += award.awarded_quotation_line.line_total

        # Stringify decimals for JSON
        result = []
        for entry in summary.values():
            result.append({
                'supplier_id': entry['supplier_id'],
                'supplier_name': entry['supplier_name'],
                'total_awarded_lines': entry['total_awarded_lines'],
                'awarded_grand_total': str(entry['awarded_grand_total']),
            })
        return result
    
    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)

