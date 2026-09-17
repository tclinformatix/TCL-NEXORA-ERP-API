from rest_framework import serializers
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils

from inventory_management.stock_adjustment.models import (
    StockAdjustment, StockAdjustmentLineItem,StockAdjustmentStatus, LOSS_REASONS
)
from inventory_management.stock_adjustment.utils.reason_account_resolver import (
    ReasonAccountResolver,
)


class StockAdjustmentLineSerializer(serializers.ModelSerializer):
    item_name = serializers.CharField(source='item.name', read_only=True)
    item_sku = serializers.CharField(source='item.sku', read_only=True)
    direction_display = serializers.CharField(source='get_direction_display', read_only=True)
    base_uom_symbol = serializers.CharField(source='item.base_uom.symbol', read_only=True)
    entered_uom_symbol = serializers.CharField(source='entered_uom.symbol', read_only=True)
    bin_code = serializers.CharField(source='bin.code', read_only=True)
    batch_number = serializers.CharField(source='batch.batch_number', read_only=True)

    class Meta:
        model = StockAdjustmentLineItem
        fields = [
            'id', 'line_no', 'item', 'item_name', 'item_sku',
            'direction', 'direction_display', 'quantity', 'base_uom_symbol',
            'entered_quantity', 'entered_uom', 'entered_uom_symbol', 'bin', 'bin_code',
            'batch', 'batch_number', 'unit_cost', 'total_cost', 'remarks',
        ]


class StockAdjustmentListSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True)
    reason_code_display = serializers.CharField(source='get_reason_code_display', read_only=True)
    is_loss_reason = serializers.BooleanField(read_only=True)

    class Meta:
        model = StockAdjustment
        fields = [
            'id', 'adjustment_no', 'status', 'status_display', 'warehouse', 'warehouse_name',
            'reason_code', 'reason_code_display', 'is_loss_reason',
            'adjustment_date', 'adjustment_value_base', 'is_reversed', 'created_at',
        ]


class StockAdjustmentDetailSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    warehouse_name = serializers.CharField(source='warehouse.name', read_only=True)
    warehouse_code = serializers.CharField(source='warehouse.code',read_only=True)
    cost_center_name = serializers.CharField(source='cost_center.cost_center_name', read_only=True)
    reason_code_display = serializers.CharField(source='get_reason_code_display', read_only=True)
    is_loss_reason = serializers.BooleanField(read_only=True)
    resolved_accounts = serializers.SerializerMethodField()
    journal_doc_no = serializers.CharField(source='journal_entry.doc_no', read_only=True, default=None)
    journal_entry_status = serializers.CharField(source='journal_entry.status', read_only=True, default=None)
    can_submit = serializers.SerializerMethodField()
    can_reverse = serializers.SerializerMethodField()
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    class Meta:
        model = StockAdjustment
        fields = [
            'id', 'adjustment_no', 'company', 'status', 'status_display',
            'warehouse', 'warehouse_name','warehouse_code', 'cost_center', 'cost_center_name', 'physical_count',
            'adjustment_date', 'reason_code', 'reason_code_display', 'is_loss_reason',
            'resolved_accounts', 'reason',
            'approved_by', 'approved_at', 'rejected_by', 'rejected_at', 'rejection_reason',
            'journal_entry', 'journal_doc_no', 'journal_entry_status', 'adjustment_value_base', 'is_reversed', 'reversal_of',
            'remarks', 'created_at', 'created_by', 'last_updated_at', 'last_updated_by',
            'can_submit','can_reverse',
            'signatory_details','signatory_history'
        ]

    def get_resolved_accounts(self, obj):
        """
        Which GL account the gain/loss leg will hit, per distinct item category on the
        lines — so a preparer sees the routing before approval rather than discovering it
        in the posted voucher. `source` says whether it came from the reason mapping or the
        item-category fallback.
        """
        resolver = ReasonAccountResolver()
        mapped = resolver.resolve(obj.company, obj.reason_code)
        rows, seen = [], set()
        for line in obj.line_items.select_related('item__sub_category__category').all():
            category = getattr(getattr(line.item, 'sub_category', None), 'category', None)
            if not category or category.pk in seen:
                continue
            seen.add(category.pk)
            account = mapped or getattr(category, 'adjustment_account', None)
            rows.append({
                'item_category': category.name,
                'account_id': str(account.pk) if account else None,
                'account_code': getattr(account, 'code', None),
                'account_name': getattr(account, 'name', None),
                'source': 'reason_mapping' if mapped else (
                    'item_category' if account else 'unresolved'),
            })
        return rows

    def get_can_reverse(self,obj):
        if obj.status == StockAdjustmentStatus.APPROVED:
            return True
        return False

    def get_can_submit(self,obj):
        if obj.status ==  StockAdjustmentStatus.DRAFT:
            return True
        return False

    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)
