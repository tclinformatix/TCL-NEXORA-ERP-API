from rest_framework import serializers
from requisition_management.models import Requisition, RequisitionLineItem
from requisition_management.utils.fulfilment_sync import requisition_fulfilment_status
from requisition_management.utils.procurement_link import purchase_order_nos_for_requisition
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils


class FulfilmentStatusMixin:
    """
    Derived fulfilment progress, shared by the list and detail serializers.

    Deliberately separate from `requisition_status`, which stays the pure approval lifecycle
    (DRAFT → SUBMITTED → APPROVED …) that signatory rounds, `can_edit` and every existing
    filter key off. A line counts as delivered when issued + transferred reaches the
    requisitioned quantity — see `fulfilment_sync.line_is_delivered`.
    """

    def get_fulfilment_status(self, obj):
        return requisition_fulfilment_status(obj.line_items.all())

    def get_purchase_order_nos(self, obj):
        """
        PO numbers derived from `PurchaseOrderLineItems.tagged_requisition_line`.

        The stored `purchase_order_no` field is left as-is: it is written on only some
        creation paths and is routinely NULL even when a PO demonstrably exists.
        """
        return purchase_order_nos_for_requisition(obj)


class RequisitionListSerializer(FulfilmentStatusMixin, serializers.ModelSerializer):
    """Serializer for listing requisitions with minimal nested data"""
    
    project_code = serializers.CharField(source='project.project_code', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    project_short_name=serializers.CharField(source='project.short_name',read_only=True)
    cost_center_name = serializers.CharField(source='cost_center.cost_center_name', read_only=True, allow_null=True)
    from_store_name = serializers.CharField(source='from_store.name', read_only=True)
    to_store_name = serializers.CharField(source='to_store.name', read_only=True)
    requested_by_name = serializers.CharField(source='requested_by.employee_full_name', read_only=True)
    created_by_name = serializers.CharField(source='created_by.employee_full_name', read_only=True)
    status_display = serializers.CharField(source='get_requisition_status_display', read_only=True)
    priority_display = serializers.CharField(source='get_priority_display', read_only=True)
    line_item_count = serializers.SerializerMethodField()
    can_raise_for_po = serializers.SerializerMethodField()
    fulfilment_status = serializers.SerializerMethodField()
    purchase_order_nos = serializers.SerializerMethodField()

    class Meta:
        model = Requisition
        fields = [
            'id', 'requisition_no', 'description',
            'project', 'project_code', 'project_name','project_short_name',
            'cost_center', 'cost_center_name',
            'from_store', 'from_store_name',
            'to_store', 'to_store_name',
            'priority', 'priority_display',
            'requisition_status', 'status_display',
            'required_by_date', 'expected_delivery_date',
            'requested_by', 'requested_by_name',
            'created_by', 'created_by_name',
            'created_at', 'total_amount',
            'raised_for_purchase_order', 'purchase_order_no', 'purchase_order_nos',
            'line_item_count','can_raise_for_po','fulfilment_status'
        ]

    def get_line_item_count(self, obj):
        return obj.line_items.count()
    
    def get_can_raise_for_po(self, obj):
        if obj.requisition_status != 'APPROVED':
            return {
                'can': False,
                'reason': f'Requisition must be APPROVED to raise for PO. Current status: {obj.get_requisition_status_display()}.',
            }

        line_items = obj.line_items.all()
        if not line_items.exists():
            return {'can': False, 'reason': 'Requisition has no line items.'}

        from procurement.purchase_order.models import RequisitionRaisedForPO
        existing_raise = (
            RequisitionRaisedForPO.objects
            .filter(requisition_no=obj)
            .exclude(status='CANCELLED')
            .prefetch_related('requisition_line_items')
            .first()
        )
        if existing_raise:
            already_raised_ids = set(
                existing_raise.requisition_line_items.values_list('id', flat=True)
            )
            all_line_item_ids = set(line_items.values_list('id', flat=True))
            if not (all_line_item_ids - already_raised_ids):
                return {'can': False, 'reason': 'All line items are already raised for PO.'}

        return {'can': True, 'reason': None}


class RequisitionDetailSerializer(FulfilmentStatusMixin, serializers.ModelSerializer):
    """Detailed serializer for single requisition view"""
    
    # Project details
    company_id = serializers.CharField(source='project.project_type.company.id',read_only=True)
    project_code = serializers.CharField(source='project.project_code', read_only=True)
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    project_short_name = serializers.CharField(source='project.short_name', read_only=True, allow_null=True)
    
    # Cost center details
    cost_center_name = serializers.CharField(source='cost_center.cost_center_name', read_only=True, allow_null=True)
    cost_center_short_name = serializers.CharField(source='cost_center.short_name', read_only=True, allow_null=True)
    
    # Warehouse details
    from_store_code = serializers.CharField(source='from_store.code', read_only=True)
    from_store_name = serializers.CharField(source='from_store.name', read_only=True)
    from_store_type = serializers.CharField(source='from_store.warehouse_type', read_only=True)
    to_store_code = serializers.CharField(source='to_store.code', read_only=True)
    to_store_name = serializers.CharField(source='to_store.name', read_only=True)
    to_store_type = serializers.CharField(source='to_store.warehouse_type', read_only=True)
    
    # Employee details
    requested_by_id = serializers.CharField(source='requested_by.employee_id', read_only=True)
    requested_by_name = serializers.CharField(source='requested_by.employee_full_name', read_only=True)
    created_by_id = serializers.CharField(source='created_by.employee_id', read_only=True)
    created_by_name = serializers.CharField(source='created_by.employee_full_name', read_only=True)
    last_updated_by_name = serializers.CharField(source='last_updated_by.employee_full_name', read_only=True, allow_null=True)
    submitted_by_name = serializers.CharField(source='submitted_by.employee_full_name', read_only=True, allow_null=True)
    rejected_by_name = serializers.CharField(source='rejected_by.employee_full_name', read_only=True, allow_null=True)

    # Display values
    status_display = serializers.CharField(source='get_requisition_status_display', read_only=True)
    priority_display = serializers.CharField(source='get_priority_display', read_only=True)

    # Computed fields
    line_item_count = serializers.SerializerMethodField()
    total_quantity = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    can_delete = serializers.SerializerMethodField()
    can_submit = serializers.SerializerMethodField()
    can_reopen = serializers.SerializerMethodField()
    fulfilment_status = serializers.SerializerMethodField()
    purchase_order_nos = serializers.SerializerMethodField()

    # signatory Details
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()

    can_raise_for_po = serializers.SerializerMethodField()

    class Meta:
        model = Requisition
        fields = [
            'id', 'company_id','requisition_no',
            # Project
            'project', 'project_code', 'project_name', 'project_short_name',
            # Cost Center
            'cost_center', 'cost_center_name', 'cost_center_short_name',
            # Warehouses
            'from_store', 'from_store_code', 'from_store_name', 'from_store_type',
            'to_store', 'to_store_code', 'to_store_name', 'to_store_type',
            # Details
            'priority', 'priority_display',
            'description', 'remarks',
            'required_by_date', 'expected_delivery_date',
            # People
            'requested_by', 'requested_by_id', 'requested_by_name',
            'created_by', 'created_by_id', 'created_by_name',
            'created_at',
            'last_updated_by', 'last_updated_by_name', 'last_updated_at',
            # Status
            'requisition_status', 'status_display',
            'submitted_by', 'submitted_by_name', 'submitted_at',
            'requisition_approval_date',
            # Rejection
            'rejected_by', 'rejected_by_name', 'rejected_at', 'rejection_reason',
            # Purchase Order
            'raised_for_purchase_order', 'purchase_order_no', 'purchase_order_nos',
            # Financials
            'total_amount',
            # Computed
            'line_item_count', 'total_quantity', 'fulfilment_status',
            'can_edit', 'can_delete', 'can_submit', 'can_reopen',

            'signatory_details','signatory_history',
            'can_raise_for_po'
        ]

    def get_can_raise_for_po(self, obj):
        if obj.requisition_status != 'APPROVED':
            return {
                'can': False,
                'reason': f'Requisition must be APPROVED to raise for PO. Current status: {obj.get_requisition_status_display()}.',
            }

        line_items = obj.line_items.all()
        if not line_items.exists():
            return {'can': False, 'reason': 'Requisition has no line items.'}

        from procurement.purchase_order.models import RequisitionRaisedForPO
        existing_raise = (
            RequisitionRaisedForPO.objects
            .filter(requisition_no=obj)
            .exclude(status='CANCELLED')
            .prefetch_related('requisition_line_items')
            .first()
        )
        if existing_raise:
            already_raised_ids = set(
                existing_raise.requisition_line_items.values_list('id', flat=True)
            )
            all_line_item_ids = set(line_items.values_list('id', flat=True))
            if not (all_line_item_ids - already_raised_ids):
                return {'can': False, 'reason': 'All line items are already raised for PO.'}

        return {'can': True, 'reason': None}

    def get_line_item_count(self, obj):
        return obj.line_items.count()

    def get_total_quantity(self, obj):
        return obj.get_total_quantity()

    def get_can_edit(self, obj):
        return obj.can_edit()

    def get_can_delete(self, obj):
        return obj.can_delete()

    def get_can_submit(self, obj):
        return obj.requisition_status == 'DRAFT' and obj.line_items.exists()

    def get_can_reopen(self, obj):
        return obj.can_reopen()

    def get_signatory_details(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_details(request,obj)

    def get_signatory_history(self,obj):
        request = self.context.get('request')
        return ERPSignatoryApprovalUtils.get_signatory_history(request,obj)


class RequisitionCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating a new requisition"""
    
    class Meta:
        model = Requisition
        fields = [
            'project', 'cost_center',
            'from_store', 'to_store',
            'priority', 'description', 'remarks',
            'required_by_date', 'expected_delivery_date'
        ]

class RequisitionUpdateSerializer(serializers.ModelSerializer):
    """Serializer for updating an existing requisition"""
    
    class Meta:
        model = Requisition
        fields = [
            'cost_center',
            'from_store', 'to_store',
            'priority', 'description', 'remarks',
            'required_by_date', 'expected_delivery_date'
        ]

    def validate(self, attrs):
        instance = self.instance

        # Check if requisition can be edited
        if instance and not instance.can_edit():
            raise serializers.ValidationError(
                f"Requisition with status '{instance.get_requisition_status_display()}' cannot be edited."
            )
        return attrs

class RequisitionMinimalSerializer(serializers.ModelSerializer):
    """Minimal serializer for dropdowns and references"""
    
    project_name = serializers.CharField(source='project.project_name', read_only=True)
    status_display = serializers.CharField(source='get_requisition_status_display', read_only=True)

    class Meta:
        model = Requisition
        fields = ['id', 'requisition_no', 'project_name', 'requisition_status', 'status_display', 'total_amount']
