from rest_framework import serializers
from django.db.models import Max
from requisition_management.models import RequisitionLineItem, Requisition
from project_management.budgeting_and_estimation.models import BOQBudgetingLine
from decimal import Decimal
from django.utils import timezone
from ..requisition_summary.models import DailyRequisitionSummaryLineItem

class LineItemListSerializer(serializers.ModelSerializer):
    """Serializer for listing line items"""

    requisition_no = serializers.CharField(source='requisition.requisition_no', read_only=True)
    item_name = serializers.CharField(source='requisition_item.name', read_only=True)
    item_sku = serializers.CharField(source='requisition_item.sku', read_only=True)
    item_id = serializers.CharField(source='requisition_item.pk',read_only=True)
    item_category = serializers.CharField(source='requisition_item.sub_category.category.name', read_only=True)
    item_sub_category = serializers.CharField(source='requisition_item.sub_category.name', read_only=True)
    uom_id = serializers.CharField(source='unit.pk',read_only=True)
    unit_name = serializers.CharField(source='unit.name', read_only=True)
    # Set when a signatory lowered the quantity during approval (read-only).
    requested_quantity = serializers.DecimalField(max_digits=18, decimal_places=3, read_only=True, allow_null=True)
    unit_symbol = serializers.CharField(source='unit.symbol', read_only=True)
    project_work_name = serializers.CharField(source='project_work.project_work_name', read_only=True, allow_null=True)
    item_type_display = serializers.CharField(source='get_requisition_item_type_display', read_only=True)
    order_status_display = serializers.CharField(source='get_order_status_display', read_only=True)
    receive_status_display = serializers.CharField(source='get_receive_status_display', read_only=True)
    # Store-issue (consumption) and store-transfer (delivery) fulfilment axes — maintained by
    # requisition_management.utils.fulfilment_sync alongside the order/receive axes above.
    issue_status_display = serializers.CharField(source='get_issue_status_display', read_only=True)
    transfer_status_display = serializers.CharField(source='get_transfer_status_display', read_only=True)
    pending_issue_quantity = serializers.SerializerMethodField()
    pending_transfer_quantity = serializers.SerializerMethodField()
    boq_planned_quantity = serializers.SerializerMethodField()
    boq_item_name = serializers.SerializerMethodField()
    can_add_to_summary = serializers.SerializerMethodField()
    is_over_budget = serializers.SerializerMethodField()
    over_budget_by = serializers.SerializerMethodField()

    class Meta:
        model = RequisitionLineItem
        fields = [
            'id', 'line_no',
            'requisition', 'requisition_no',
            'requisition_item', 'item_name', 'item_sku',
            'item_id','uom_id',
            'item_category', 'item_sub_category',
            'requisition_item_type', 'item_type_display',
            'project_work', 'project_work_name',
            'requisition_quantity', 'requested_quantity', 'unit', 'unit_name', 'unit_symbol',
            'unit_price', 'line_total',
            'total_committed_quantity_on_requisition_date',
            'remaining_quantity_on_requisition_date',
            'boq_planned_quantity', 'boq_item_name',
            'is_over_budget', 'over_budget_by',
            'ordered_quantity', 'received_quantity',
            'order_status', 'order_status_display',
            'receive_status', 'receive_status_display',
            'issued_quantity', 'issue_status', 'issue_status_display',
            'pending_issue_quantity',
            'transferred_quantity', 'transfer_status', 'transfer_status_display',
            'pending_transfer_quantity',
            'requisition_remarks', 'specification',
            'created_at', 'updated_at',
            'can_add_to_summary'
        ]

    def get_pending_issue_quantity(self, obj):
        return obj.get_pending_issue_quantity()

    def get_pending_transfer_quantity(self, obj):
        return obj.get_pending_transfer_quantity()

    def get_boq_planned_quantity(self, obj):
        if obj.boq_budgeting_line_id:
            return obj.boq_budgeting_line.planned_quantity
        return None

    def get_boq_item_name(self, obj):
        """BOQ header-line item name for budgeted lines; None for general items."""
        if not obj.boq_budgeting_line_id:
            return None
        try:
            return obj.boq_budgeting_line.boq_budgeting_header.boq_header_line.item_name
        except AttributeError:
            return None

    def _over_budget_info(self, obj):
        """
        Over-budget for a line, derived from the stored budget snapshot (the same
        figures shown in the table). This is status-agnostic and does not re-resolve
        the budget line live — which previously failed for SUBMITTED/APPROVED lines
        or when the approved-BOQ-header traversal returned nothing.

        Returns (is_over_budget, over_budget_by).
        """
        # General items are never budget-tracked → never over budget.
        if obj.requisition_item_type != 'BUDGETED_BOQ_ITEMS':
            return False, None

        remaining = obj.remaining_quantity_on_requisition_date
        if remaining is None:
            return False, None

        # SUBMITTED/APPROVED lines are netted into the snapshot, so a negative
        # remaining means total commitments already exceed the budget.
        if remaining < 0:
            return True, float(-remaining)

        # DRAFT lines are NOT in the committed total, so the snapshot excludes this
        # line — check whether its own quantity would exceed what remains.
        status = obj.requisition.requisition_status if obj.requisition_id else None
        qty = obj.requisition_quantity
        if status == 'DRAFT' and qty is not None and qty > remaining:
            return True, float(qty - remaining)

        return False, None

    def get_is_over_budget(self, obj):
        return self._over_budget_info(obj)[0]

    def get_over_budget_by(self, obj):
        return self._over_budget_info(obj)[1]

    def get_can_add_to_summary(self,obj):
        today = timezone.localdate()
        if DailyRequisitionSummaryLineItem.objects.filter(
            summary_header__date=today,
            requisition_line=obj,
        ).exists():
            return False
        return True


class LineItemDetailSerializer(serializers.ModelSerializer):
    """Detailed serializer for single line item"""
    
    # Requisition details
    requisition_no = serializers.CharField(source='requisition.requisition_no', read_only=True)
    requisition_status = serializers.CharField(source='requisition.requisition_status', read_only=True)
    project_code = serializers.CharField(source='requisition.project.project_code', read_only=True)
    project_name = serializers.CharField(source='requisition.project.project_name', read_only=True)
    
    # Item details
    item_name = serializers.CharField(source='requisition_item.name', read_only=True)
    item_sku = serializers.CharField(source='requisition_item.sku', read_only=True)
    item_category = serializers.CharField(source='requisition_item.sub_category.category.name', read_only=True)
    item_sub_category = serializers.CharField(source='requisition_item.sub_category.name', read_only=True)
    is_stock_item = serializers.BooleanField(source='requisition_item.is_stock_item', read_only=True)
    is_service = serializers.BooleanField(source='requisition_item.is_service', read_only=True)
    
    # Unit details
    unit_name = serializers.CharField(source='unit.name', read_only=True)
    # Set when a signatory lowered the quantity during approval (read-only).
    requested_quantity = serializers.DecimalField(max_digits=18, decimal_places=3, read_only=True, allow_null=True)
    unit_symbol = serializers.CharField(source='unit.symbol', read_only=True)
    
    # Project work details
    project_work_id = serializers.CharField(source='project_work.project_work_id', read_only=True, allow_null=True)
    project_work_name = serializers.CharField(source='project_work.project_work_name', read_only=True, allow_null=True)
    project_work_status = serializers.CharField(source='project_work.project_work_status', read_only=True, allow_null=True)
    
    # Display values
    item_type_display = serializers.CharField(source='get_requisition_item_type_display', read_only=True)
    order_status_display = serializers.CharField(source='get_order_status_display', read_only=True)
    receive_status_display = serializers.CharField(source='get_receive_status_display', read_only=True)
    issue_status_display = serializers.CharField(source='get_issue_status_display', read_only=True)
    transfer_status_display = serializers.CharField(source='get_transfer_status_display', read_only=True)

    # Computed fields
    pending_order_quantity = serializers.SerializerMethodField()
    pending_receive_quantity = serializers.SerializerMethodField()
    pending_issue_quantity = serializers.SerializerMethodField()
    pending_transfer_quantity = serializers.SerializerMethodField()
    budget_quantity = serializers.SerializerMethodField()
    projected_remaining_on_approval = serializers.SerializerMethodField()
    remaining_quantity_on_budget = serializers.SerializerMethodField()
    budget_info = serializers.SerializerMethodField()
    can_add_to_summary = serializers.SerializerMethodField()

    class Meta:
        model = RequisitionLineItem
        fields = [
            'id', 'line_no',
            # Requisition
            'requisition', 'requisition_no', 'requisition_status',
            'project_code', 'project_name',
            # Item
            'requisition_item', 'item_name', 'item_sku',
            'item_category', 'item_sub_category',
            'is_stock_item', 'is_service',
            'requisition_item_type', 'item_type_display',
            # Project work
            'project_work', 'project_work_id', 'project_work_name', 'project_work_status',
            # Quantity & Pricing
            'requisition_quantity', 'requested_quantity', 'unit', 'unit_name', 'unit_symbol',
            'unit_price', 'line_total',
            # Budget tracking — snapshot at creation (the "before" state)
            'total_committed_quantity_on_requisition_date',
            'remaining_quantity_on_requisition_date',
            # Budget tracking — derived from snapshot (explicit "after" at creation time)
            'projected_remaining_on_approval',
            # Budget tracking — live / computed (current "after" state)
            'budget_quantity',
            'remaining_quantity_on_budget',
            # Order tracking
            'ordered_quantity', 'received_quantity',
            'order_status', 'order_status_display',
            'receive_status', 'receive_status_display',
            'pending_order_quantity', 'pending_receive_quantity',
            # Store-issue (consumption) and store-transfer (delivery) tracking
            'issued_quantity', 'issue_status', 'issue_status_display',
            'pending_issue_quantity',
            'transferred_quantity', 'transfer_status', 'transfer_status_display',
            'pending_transfer_quantity',
            # Details
            'requisition_remarks', 'specification',
            # Budget info
            'budget_info',
            # Timestamps
            'created_at', 'updated_at',
            'can_add_to_summary'
        ]

    def get_pending_order_quantity(self, obj):
        return obj.get_pending_quantity()

    def get_pending_receive_quantity(self, obj):
        return obj.get_pending_receive_quantity()

    def get_pending_issue_quantity(self, obj):
        return obj.get_pending_issue_quantity()

    def get_pending_transfer_quantity(self, obj):
        return obj.get_pending_transfer_quantity()

    def get_budget_quantity(self, obj):
        """Planned quantity from the BOQ budget line (live lookup)."""
        ctx = self.context.get('budget_info', {}).get(str(obj.id)) or {}
        if ctx and ctx.get('planned_quantity') is not None:
            return ctx['planned_quantity']
        return None

    def get_projected_remaining_on_approval(self, obj):
        """
        Budget remaining after this line item's quantity is committed.
        remaining_quantity_on_requisition_date already accounts for this line's
        own requisition_quantity, so this field returns it directly.
        A negative value means this line exceeded the available budget at creation time.
        """
        if obj.remaining_quantity_on_requisition_date is None:
            return None
        return float(obj.remaining_quantity_on_requisition_date)

    def get_remaining_quantity_on_budget(self, obj):
        """
        Live remaining budget = budget_quantity - current total committed
        (SUBMITTED + APPROVED).  Passed in context as 'remaining_quantity_on_budget'.
        """
        return self.context.get('remaining_quantity_on_budget', {}).get(str(obj.id))

    def get_budget_info(self, obj):
        """Full budget info dict from context if available."""
        return self.context.get('budget_info', {}).get(str(obj.id), None)
    
    def get_can_add_to_summary(self,obj):
        today = timezone.localdate()
        if DailyRequisitionSummaryLineItem.objects.filter(
            summary_header__date=today,
            requisition_line=obj,
        ).exists():
            return False
        return True


class LineItemCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating a new line item"""
    
    class Meta:
        model = RequisitionLineItem
        fields = [
            'requisition', 'requisition_item', 'requisition_item_type',
            'project_work', 'requisition_quantity', 'unit',
            'unit_price', 'requisition_remarks', 'specification',
            'boq_budgeting_line'
        ]

    def validate_requisition(self, value):
        """Ensure requisition is editable"""
        if not value.can_edit():
            raise serializers.ValidationError(
                f"Cannot add items to requisition with status '{value.get_requisition_status_display()}'."
            )
        return value

    def validate_requisition_quantity(self, value):
        """Ensure quantity is positive"""
        if value <= 0:
            raise serializers.ValidationError("Quantity must be greater than zero.")
        return value

    def validate_unit_price(self, value):
        """Ensure unit price is non-negative"""
        if value <= 0:
            raise serializers.ValidationError("Unit price must be greater than 1.")
        return value
    
    def validate(self, attrs):
        """Cross-field validation driven by requisition_item_type."""
        requisition = attrs.get('requisition')
        project_work = attrs.get('project_work')
        boq_budgeting_line = attrs.get('boq_budgeting_line')
        requisition_item = attrs.get('requisition_item')
        item_type = attrs.get('requisition_item_type')

        # Validate project_work belongs to same project as requisition
        if project_work and requisition:
            if project_work.project != requisition.project:
                raise serializers.ValidationError({
                    'project_work': 'Project work must belong to the same project as the requisition.'
                })

        # ── Budget-linkage rules per item type ────────────────────────────────
        if item_type == 'BUDGETED_BOQ_ITEMS':
            if not project_work:
                raise serializers.ValidationError({
                    'project_work': 'Project work is required for budgeted BOQ items.'
                })
            if not boq_budgeting_line:
                raise serializers.ValidationError({
                    'boq_budgeting_line': 'A budget item must be selected for budgeted BOQ items.'
                })
            if requisition_item and boq_budgeting_line.boq_item != requisition_item:
                raise serializers.ValidationError({
                    'boq_budgeting_line': 'The budget item must match the selected requisition item.'
                })
        elif item_type == 'GENERAL_ITEMS':
            # General items never carry budget linkage, but may still be tagged
            # with a project_work for informational tracking — only the budget
            # line is dropped so the stored row stays consistent with the invariant.
            attrs['boq_budgeting_line'] = None

        return attrs

    def create(self, validated_data):
        requisition = validated_data['requisition']
        last_line_no = (
            RequisitionLineItem.objects
            .filter(requisition=requisition)
            .aggregate(max_line=Max('line_no'))
            ['max_line']
        ) or 0
        validated_data['line_no'] = last_line_no + 1
        return super().create(validated_data)


class LineItemUpdateSerializer(serializers.ModelSerializer):
    """Serializer for updating a line item"""
    
    class Meta:
        model = RequisitionLineItem
        fields = [
            'requisition_item_type', 'project_work',
            'requisition_quantity', 'unit', 'unit_price',
            'requisition_remarks', 'specification',
            'boq_budgeting_line'
        ]

    def validate(self, attrs):
        instance = self.instance
        
        # Check if parent requisition can be edited
        if instance and not instance.requisition.can_edit():
            raise serializers.ValidationError(
                f"Cannot edit items in requisition with status '{instance.requisition.get_requisition_status_display()}'."
            )
        
        # Validate quantity
        if 'requisition_quantity' in attrs and attrs['requisition_quantity'] <= 0:
            raise serializers.ValidationError({
                'requisition_quantity': 'Quantity must be greater than zero.'
            })
        
        # Validate unit price
        if 'unit_price' in attrs and attrs['unit_price'] < 0:
            raise serializers.ValidationError({
                'unit_price': 'Unit price cannot be negative.'
            })
        
        # Validate project_work
        project_work = attrs.get('project_work')
        if project_work and instance:
            if project_work.project != instance.requisition.project:
                raise serializers.ValidationError({
                    'project_work': 'Project work must belong to the same project as the requisition.'
                })

        # ── Budget-linkage rules per item type (partial-update aware) ─────────
        # Fall back to the stored value for any field not present in this PATCH.
        item_type = attrs.get('requisition_item_type', getattr(instance, 'requisition_item_type', None))
        eff_project_work = attrs.get('project_work', getattr(instance, 'project_work', None))
        eff_boq_line = attrs.get('boq_budgeting_line', getattr(instance, 'boq_budgeting_line', None))
        eff_item = getattr(instance, 'requisition_item', None)

        if item_type == 'BUDGETED_BOQ_ITEMS':
            if not eff_project_work:
                raise serializers.ValidationError({
                    'project_work': 'Project work is required for budgeted BOQ items.'
                })
            if not eff_boq_line:
                raise serializers.ValidationError({
                    'boq_budgeting_line': 'A budget item must be selected for budgeted BOQ items.'
                })
            if eff_item and eff_boq_line.boq_item != eff_item:
                raise serializers.ValidationError({
                    'boq_budgeting_line': 'The budget item must match the selected requisition item.'
                })
        elif item_type == 'GENERAL_ITEMS':
            # Force the budget-linkage invariant whenever the line is (or becomes)
            # general; project_work may still be set/kept for informational tracking.
            attrs['boq_budgeting_line'] = None

        return attrs


class LineItemBulkCreateSerializer(serializers.Serializer):
    """Serializer for bulk creating line items"""
    
    requisition = serializers.UUIDField()
    items = serializers.ListField(
        child=serializers.DictField(),
        min_length=1,
        max_length=100
    )

    def validate_requisition(self, value):
        """Validate requisition exists and is editable"""
        try:
            requisition = Requisition.objects.get(id=value)
            if not requisition.can_edit():
                raise serializers.ValidationError(
                    f"Cannot add items to requisition with status '{requisition.get_requisition_status_display()}'."
                )
            return requisition
        except Requisition.DoesNotExist:
            raise serializers.ValidationError("Requisition not found.")

    def validate_items(self, value):
        """Validate each item in the list"""
        required_fields = ['requisition_item', 'requisition_quantity', 'unit']
        errors = []
        
        for idx, item in enumerate(value):
            item_errors = {}
            
            # Check required fields
            for field in required_fields:
                if field not in item:
                    item_errors[field] = f"This field is required."
            
            # Validate quantity
            if 'requisition_quantity' in item:
                try:
                    qty = Decimal(str(item['requisition_quantity']))
                    if qty <= 0:
                        item_errors['requisition_quantity'] = "Quantity must be greater than zero."
                except:
                    item_errors['requisition_quantity'] = "Invalid quantity value."
            
            # Validate unit_price if provided
            if 'unit_price' in item:
                try:
                    price = Decimal(str(item['unit_price']))
                    if price < 0:
                        item_errors['unit_price'] = "Unit price cannot be negative."
                except:
                    item_errors['unit_price'] = "Invalid unit price value."

            # Validate boq_budgeting_line item matches requisition_item
            if 'boq_budgeting_line' in item and item['boq_budgeting_line'] and 'requisition_item' in item:
                try:
                    boq_line = BOQBudgetingLine.objects.get(id=item['boq_budgeting_line'])
                    req_item_id = item['requisition_item']
                    if str(boq_line.boq_item_id) != str(req_item_id):
                        item_errors['boq_budgeting_line'] = "BOQ Budgeting Item and Requisition Item must be same."
                except BOQBudgetingLine.DoesNotExist:
                    item_errors['boq_budgeting_line'] = "BOQ Budgeting Line not found."

            if item_errors:
                errors.append({f"item_{idx}": item_errors})
        
        if errors:
            raise serializers.ValidationError(errors)
        
        return value


class LineItemBulkDeleteSerializer(serializers.Serializer):
    """Serializer for bulk deleting line items"""
    
    requisition = serializers.UUIDField()
    line_item_ids = serializers.ListField(
        child=serializers.UUIDField(),
        min_length=1,
        max_length=100
    )

    def validate_requisition(self, value):
        """Validate requisition exists and is editable"""
        try:
            requisition = Requisition.objects.get(id=value)
            if not requisition.can_edit():
                raise serializers.ValidationError(
                    f"Cannot delete items from requisition with status '{requisition.get_requisition_status_display()}'."
                )
            return requisition
        except Requisition.DoesNotExist:
            raise serializers.ValidationError("Requisition not found.")


class LineItemMinimalSerializer(serializers.ModelSerializer):
    """Minimal serializer for references"""

    item_name = serializers.CharField(source='requisition_item.name', read_only=True)
    unit_symbol = serializers.CharField(source='unit.symbol', read_only=True)

    class Meta:
        model = RequisitionLineItem
        fields = ['id', 'line_no', 'item_name', 'requisition_quantity', 'unit_symbol', 'line_total']


class LineItemSlimSerializer(serializers.ModelSerializer):
    """Slim serializer for fetch-by-params matched_line_items — requisition + BOQ titles only."""

    requisition_no = serializers.CharField(source='requisition.requisition_no', read_only=True)
    project = serializers.CharField(source='requisition.project.project_code', read_only=True)
    project_code = serializers.CharField(source='requisition.project.project_code', read_only=True)
    project_name = serializers.CharField(source='requisition.project.project_name', read_only=True)
    unit_symbol = serializers.CharField(source='unit.symbol', read_only=True)
    project_work_id = serializers.CharField(source='project_work.project_work_id', read_only=True, default=None)
    project_work_name = serializers.CharField(source='project_work.project_work_name', read_only=True, default=None)
    requisition_created_at = serializers.DateTimeField(source='requisition.created_at', read_only=True)
    boq_title = serializers.SerializerMethodField()
    budget_title = serializers.SerializerMethodField()
    requisition_status = serializers.SerializerMethodField()
    requisition_status_code = serializers.CharField(source='requisition.requisition_status', read_only=True)

    class Meta:
        model = RequisitionLineItem
        fields = [
            'id',
            'requisition',
            'requisition_no',
            'project',
            'project_code',
            'project_name',
            'project_work_id',
            'project_work_name',
            'requisition_created_at',
            'boq_title',
            'budget_title',
            'requisition_quantity',
            'unit_price',
            'unit_symbol',
            'line_total',
            'requisition_status',
            'requisition_status_code',
        ]

    def get_requisition_status(self,obj):
        return obj.requisition.get_requisition_status_display()

    def get_boq_title(self, obj):
        try:
            return obj.boq_budgeting_line.boq_budgeting_header.boq_header_line.boq_header.title
        except AttributeError:
            return None

    def get_budget_title(self, obj):
        try:
            return obj.boq_budgeting_line.boq_budgeting_header.title
        except AttributeError:
            return None