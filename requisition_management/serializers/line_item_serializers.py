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
    unit_symbol = serializers.CharField(source='unit.symbol', read_only=True)
    project_work_name = serializers.CharField(source='project_work.project_work_name', read_only=True, allow_null=True)
    item_type_display = serializers.CharField(source='get_requisition_item_type_display', read_only=True)
    order_status_display = serializers.CharField(source='get_order_status_display', read_only=True)
    receive_status_display = serializers.CharField(source='get_receive_status_display', read_only=True)
    boq_planned_quantity = serializers.SerializerMethodField()
    can_add_to_summary = serializers.SerializerMethodField()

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
            'requisition_quantity', 'unit', 'unit_name', 'unit_symbol',
            'unit_price', 'line_total',
            'total_committed_quantity_on_requisition_date',
            'remaining_quantity_on_requisition_date',
            'boq_planned_quantity',
            'ordered_quantity', 'received_quantity',
            'order_status', 'order_status_display',
            'receive_status', 'receive_status_display',
            'requisition_remarks', 'specification',
            'created_at', 'updated_at',
            'can_add_to_summary'
        ]

    def get_boq_planned_quantity(self, obj):
        if obj.boq_budgeting_line_id:
            return obj.boq_budgeting_line.planned_quantity
        return None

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
    unit_symbol = serializers.CharField(source='unit.symbol', read_only=True)
    
    # Project work details
    project_work_id = serializers.CharField(source='project_work.project_work_id', read_only=True, allow_null=True)
    project_work_name = serializers.CharField(source='project_work.project_work_name', read_only=True, allow_null=True)
    project_work_status = serializers.CharField(source='project_work.project_work_status', read_only=True, allow_null=True)
    
    # Display values
    item_type_display = serializers.CharField(source='get_requisition_item_type_display', read_only=True)
    order_status_display = serializers.CharField(source='get_order_status_display', read_only=True)
    receive_status_display = serializers.CharField(source='get_receive_status_display', read_only=True)
    
    # Computed fields
    pending_order_quantity = serializers.SerializerMethodField()
    pending_receive_quantity = serializers.SerializerMethodField()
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
            'requisition_quantity', 'unit', 'unit_name', 'unit_symbol',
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
        if value < 0:
            raise serializers.ValidationError("Unit price cannot be negative.")
        return value
    
    def validate_boq_budgeting_line(self,value):
        if not value:
            raise serializers.ValidationError("BOQ Budgeting Line is required")
        return value

    def validate(self, attrs):
        """Cross-field validation"""
        requisition = attrs.get('requisition')
        project_work = attrs.get('project_work')
        boq_budgeting_line = attrs.get('boq_budgeting_line')
        requisition_item = attrs.get('requisition_item')

        # Validate project_work belongs to same project as requisition
        if project_work and requisition:
            if project_work.project != requisition.project:
                raise serializers.ValidationError({
                    'project_work': 'Project work must belong to the same project as the requisition.'
                })
        
        if requisition_item and boq_budgeting_line and boq_budgeting_line.boq_item != requisition_item:
            raise serializers.ValidationError("BOQ Budgeting Item and Requisition Item must be same")
        
        # if RequisitionLineItem.objects.filter(requisition=requisition,requisition_item=requisition_item).exists():
        #     raise serializers.ValidationError("Item already exists in this requisition.")
        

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